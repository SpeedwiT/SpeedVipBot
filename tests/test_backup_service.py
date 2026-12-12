"""Backup service: create → inspect → restore round trip, key change, invalid files, restore flag, auto job."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from aiogram.methods import SendDocument, SendMessage
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select, text

from app.core.context import RESTORE_FLAG_KEY, build_app
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind
from app.db.models import Invoice, Panel, Service, Setting, User, VpsServer
from app.jobs import backup as jobs
from app.services import backup as svc
from app.services.settings import K
from app.texts import backup as t
from tests.tg import TEXT_METHODS, msg_text
from app.texts import common
from tests.factories import make_panel, make_product, make_service, make_user

TRICKY = 'خط اول\nخط دوم، با "نقل‌قول" و ویرگول, comma'


@pytest.fixture
def bdir(app, tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "backups"
    monkeypatch.setattr(app.config, "backup_dir", str(folder))
    return folder


async def seed(app) -> dict[str, Any]:
    async with app.session_factory() as session:
        await make_user(session, 4001, full_name="علی رضایی", username="ali_r", balance=150_000)
        await make_user(session, 4002, full_name="", username=None, referred_by=4001)  # empty vs NULL
        await make_user(session, 4003, full_name=TRICKY, username="tricky", referred_by=4002)
        panel = await make_panel(session, app, password="p@ss-واژه", name="پنل اصلی")
        panel.api_token_enc = app.cipher.encrypt("token-123")
        product = await make_product(session, ProductKind.VPS, title="سرور ۲ هسته", price=450_000, specs={"cpu": "2 vCPU", "ram": "4 GB"})
        service = await make_service(
            session, 4001, ProductKind.VPS, title="سرور آلمان", price=450_000, product_id=product.id,
            expires_at=datetime(2026, 12, 1, 10, 30, 15, 123456, tzinfo=timezone.utc), reminders_sent=[3, 1],
            admin_note=None,
        )
        session.add(VpsServer(service_id=service.id, os_version="24.04", ip_address="203.0.113.7",
                              password_enc=app.cipher.encrypt("rootpw"), specs={"disk": "40 GB", "نکته": TRICKY}))
        session.add(Invoice(code="TXN-0123456789", user_id=4001, kind=InvoiceKind.PURCHASE.value,
                            method=PaymentMethod.WALLET.value, status=InvoiceStatus.PAID.value, amount=450_000,
                            service_id=service.id, gateway_data={"a": [1, 2], "b": None}, description="",
                            admin_note=TRICKY, paid_at=datetime.now(timezone.utc)))
        await session.commit()
        ids = {"panel": panel.id, "service": service.id}
    await app.settings.set(K.ZARINPAL_MERCHANT, "merchant-secret-1")
    await app.settings.set(K.SHOP_NAME, "فروشگاه سرعت")
    return ids


async def snapshot(app) -> dict[str, Any]:
    async with app.session_factory() as session:
        users = [
            (u.id, u.username, u.full_name, u.balance, u.referred_by, u.created_at)
            for u in (await session.execute(select(User).order_by(User.id))).scalars()
        ]
        services = [
            (s.id, s.title, s.price, s.expires_at, s.reminders_sent, s.admin_note, s.vps.specs if s.vps else None)
            for s in (await session.execute(select(Service).order_by(Service.id))).scalars()
        ]
        invoices = [
            (i.id, i.code, i.amount, i.gateway_data, i.description, i.admin_note, i.paid_at)
            for i in (await session.execute(select(Invoice).order_by(Invoice.id))).scalars()
        ]
        settings = {s.key: s.value for s in (await session.execute(select(Setting))).scalars()}
    settings.pop(K.BACKUP_LAST_AT, None)
    return {"users": users, "services": services, "invoices": invoices, "settings": settings}


def repack(src: Path, dst: Path, *, change: dict[str, bytes] | None = None, manifest_patch: dict[str, Any] | None = None,
           rehash: bool = False, extra: dict[str, bytes] | None = None) -> Path:
    members: dict[str, bytes] = {}
    with tarfile.open(src, "r:gz") as tar:
        for info in tar:
            members[info.name] = tar.extractfile(info).read()
    members.update(change or {})
    manifest = json.loads(members["manifest.json"])
    manifest.update(manifest_patch or {})
    if rehash:
        manifest["files"] = {n: hashlib.sha256(members[n]).hexdigest() for n in manifest["files"]}
    members["manifest.json"] = json.dumps(manifest).encode()
    members.update(extra or {})
    with tarfile.open(dst, "w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return dst


# ---------------------------------------------------------------- create / inspect


async def test_create_and_inspect(app, bdir):
    await seed(app)
    info = await svc.create_backup(app, source="bot")
    assert svc.NAME_RE.match(info.path.name) and info.path.parent == bdir
    assert info.size == info.path.stat().st_size > 0
    assert info.tables["users"] == 3 and info.tables["services"] == 1 and info.tables["invoices"] == 1
    assert info.rows == sum(info.tables.values())
    assert oct(info.path.stat().st_mode & 0o777) == "0o600"
    assert not [p for p in bdir.iterdir() if p.name.startswith(".")]  # no temp leftovers
    assert await app.settings.get(K.BACKUP_LAST_AT)

    manifest = await svc.inspect_backup(info.path)
    assert manifest.alembic_revision == svc.head_revision()
    assert manifest.source == "bot" and manifest.tables == info.tables
    assert manifest.secret_key == app.config.secret_key.get_secret_value()
    assert manifest.key_fingerprint == svc.fingerprint(manifest.secret_key)
    with tarfile.open(info.path) as tar:
        names = tar.getnames()
        assert names[0] == "manifest.json"
        assert set(manifest.files) == {n for n in names if n.startswith("data/")}
        header = tar.extractfile("data/users.csv").read().decode().splitlines()[0]
    assert header.split(",")[:3] == ["id", "username", "full_name"]
    listed = svc.list_backups(bdir)
    assert [b.name for b in listed] == [info.path.name]


async def test_snapshot_is_repeatable_read_only(app):
    async with app.session_factory() as session:
        conn = await session.connection(execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True})
        await conn.execute(text("SELECT 1"))
        assert (await conn.execute(text("SHOW transaction_isolation"))).scalar() == "repeatable read"
        assert (await conn.execute(text("SHOW transaction_read_only"))).scalar() == "on"


async def test_list_prune_ignores_other_files(app, bdir):
    bdir.mkdir(parents=True)
    names = [f"speedvipbot-backup-2026100{i}-120000.tar.gz" for i in range(1, 6)]
    for name in names:
        (bdir / name).write_bytes(b"x")
    (bdir / "notes.txt").write_text("keep me")
    listed = svc.list_backups(bdir)
    assert [b.name for b in listed] == list(reversed(names))
    assert listed[0].created_at == datetime(2026, 10, 5, 12, tzinfo=timezone.utc)
    deleted = svc.prune(bdir, 2)
    assert sorted(p.name for p in deleted) == names[:3]
    assert (bdir / "notes.txt").exists()
    assert svc.prune(bdir, 0) == [bdir / names[3]]  # keep is at least 1


async def test_create_prunes_to_keep(app, bdir):
    await app.settings.set(K.BACKUP_KEEP, 2)
    bdir.mkdir(parents=True)
    for i in range(1, 4):
        (bdir / f"speedvipbot-backup-2025010{i}-000000.tar.gz").write_bytes(b"old")
    info = await svc.create_backup(app, source="cli")
    names = [b.name for b in svc.list_backups(bdir)]
    assert names == [info.path.name, "speedvipbot-backup-20250103-000000.tar.gz"]


# ---------------------------------------------------------------- restore


async def test_restore_round_trip(app, bdir, tg):
    ids = await seed(app)
    before = await snapshot(app)
    info = await svc.create_backup(app, source="bot")

    # change everything after the backup
    async with app.session_factory() as session:
        await session.execute(text("UPDATE users SET full_name = 'changed', balance = 1"))
        await session.execute(text("DELETE FROM invoices"))
        session.add(User(id=4999, full_name="new"))
        await session.commit()
    await app.settings.set(K.ZARINPAL_MERCHANT, "other")
    await app.settings.set(K.SHOP_NAME, "عوض شد")

    seen: dict[str, Any] = {}

    async def progress(step: str) -> None:
        if step == "load data":
            seen["flag"] = await app.redis.exists(RESTORE_FLAG_KEY)
            await tg.send("/start")  # the bot answers RESTORING without touching the DB
            seen["texts"] = tg.texts()

    report = await svc.restore_backup(app, info.path, progress=progress)
    assert seen["flag"] == 1
    assert any(common.RESTORING in x for x in seen["texts"])
    assert not await app.redis.exists(RESTORE_FLAG_KEY)
    assert report.tables["users"] == 3 and report.rows == info.rows
    assert report.reencrypted == 0
    assert report.safety_backup is not None and report.safety_backup.exists()

    after = await snapshot(app)
    assert after == before
    assert after["users"][1][1] is None and after["users"][1][2] == ""  # NULL vs empty string kept
    assert after["users"][2][2] == TRICKY
    assert await app.settings.get(K.SHOP_NAME) == "فروشگاه سرعت"
    assert await app.settings.get(K.ZARINPAL_MERCHANT) == "merchant-secret-1"
    async with app.session_factory() as session:
        panel = await session.get(Panel, ids["panel"])
        assert app.cipher.decrypt(panel.password_enc) == "p@ss-واژه"
        assert (await session.execute(text("SELECT version_num FROM alembic_version"))).scalar() == svc.head_revision()
    # sequences continue after the restored ids
    async with app.session_factory() as session:
        service = await make_service(session, 4001, ProductKind.VPN, title="جدید")
        assert service.id == ids["service"] + 1
        await make_panel(session, app, name="دوم")


async def test_restore_with_different_secret_key_reencrypts(app, bdir, config, session_factory, redis):
    ids = await seed(app)
    info = await svc.create_backup(app, source="bot")
    other_config = config.model_copy(update={"secret_key": SecretStr(Fernet.generate_key().decode()), "backup_dir": str(bdir)})
    other = build_app(other_config, session_factory, redis, None)
    try:
        report = await svc.restore_backup(other, info.path, safety_backup=False)
        assert report.reencrypted == 4  # panel password + token, VPS password, gateway merchant
        assert report.reencrypt_failed == 0
        async with other.session_factory() as session:
            panel = await session.get(Panel, ids["panel"])
            assert other.cipher.decrypt(panel.password_enc) == "p@ss-واژه"
            assert other.cipher.decrypt(panel.api_token_enc) == "token-123"
            vps = await session.get(VpsServer, ids["service"])
            assert other.cipher.decrypt(vps.password_enc) == "rootpw"
            with pytest.raises(ValueError):
                app.cipher.decrypt(panel.password_enc)
        assert await other.settings.get(K.ZARINPAL_MERCHANT) == "merchant-secret-1"
    finally:
        await other.close()


async def test_restore_refused_while_another_restore_runs(app, bdir):
    info = await svc.create_backup(app, source="bot")
    await app.redis.set(RESTORE_FLAG_KEY, "x", ex=60)
    with pytest.raises(svc.BackupError) as exc:
        await svc.restore_backup(app, info.path)
    assert exc.value.message == t.ERR_BUSY
    assert await app.redis.exists(RESTORE_FLAG_KEY)  # not ours: left alone


# ---------------------------------------------------------------- invalid files


@pytest.mark.parametrize(
    "case, message",
    [
        ("garbage", t.ERR_CORRUPT),
        ("truncated", t.ERR_CORRUPT),
        ("foreign", t.ERR_NOT_OURS),
        ("wrong_marker", t.ERR_NOT_OURS),
        ("tampered", t.ERR_TAMPERED),
        ("extra_file", t.ERR_NOT_OURS),
        ("bad_fingerprint", t.ERR_TAMPERED),
        ("newer_format", t.ERR_NEWER_FORMAT),
        ("newer_revision", t.ERR_NEWER_REVISION),
        ("missing", t.ERR_NOT_FOUND),
    ],
)
async def test_invalid_backups_rejected(app, bdir, tmp_path, case, message):
    await seed(app)
    good = (await svc.create_backup(app, source="bot")).path
    bad = tmp_path / "bad.tar.gz"
    if case == "garbage":
        bad.write_bytes(b"this is not a gzip file")
    elif case == "truncated":
        bad.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    elif case == "foreign":
        with tarfile.open(bad, "w:gz") as tar:
            data = b"hello"
            info = tarfile.TarInfo("readme.txt")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    elif case == "wrong_marker":
        repack(good, bad, manifest_patch={"format": "other-bot"})
    elif case == "tampered":
        repack(good, bad, change={"data/users.csv": b"id,username\n1,evil\n"})
    elif case == "extra_file":
        repack(good, bad, extra={"../evil.sh": b"rm -rf /"})
    elif case == "bad_fingerprint":
        repack(good, bad, manifest_patch={"key_fingerprint": "0" * 16})
    elif case == "newer_format":
        repack(good, bad, manifest_patch={"format_version": 99})
    elif case == "newer_revision":
        repack(good, bad, manifest_patch={"alembic_revision": "ffffffffffff"}, rehash=True)
    with pytest.raises(svc.BackupError) as exc:
        await svc.inspect_backup(bad)
    assert exc.value.message == message
    assert exc.value.invalid
    # restore refuses before touching anything
    with pytest.raises(svc.BackupError):
        await svc.restore_backup(app, bad)
    async with app.session_factory() as session:
        assert await session.get(User, 4001) is not None
    assert not await app.redis.exists(RESTORE_FLAG_KEY)


async def test_restore_failure_leaves_usable_schema(app, bdir, tmp_path):
    await seed(app)
    good = (await svc.create_backup(app, source="bot")).path
    broken = repack(good, tmp_path / "broken.tar.gz", change={"data/users.csv": b"id,no_such_column\n1,x\n"}, rehash=True)
    with pytest.raises(svc.BackupError) as exc:
        await svc.restore_backup(app, broken, safety_backup=False)
    assert t.STEP_LOAD in exc.value.message
    assert not await app.redis.exists(RESTORE_FLAG_KEY)
    async with app.session_factory() as session:  # empty, but the schema exists
        assert (await session.execute(text("SELECT count(*) FROM users"))).scalar() == 0
    # restoring the good file again brings everything back
    await svc.restore_backup(app, good, safety_backup=False)
    async with app.session_factory() as session:
        assert await session.get(User, 4001) is not None


# ---------------------------------------------------------------- automatic backups


async def test_auto_backup_due_lock_send_prune(app, bot, bdir, mock_session):
    await seed(app)
    await app.settings.set(K.BACKUP_KEEP, 1)
    assert await jobs.run_auto_backup(app, bot) == "done"
    docs = [r for r in mock_session.requests if isinstance(r, SendDocument)]
    assert [int(d.chat_id) for d in docs] == [1000]
    assert "فروشگاه سرعت" in docs[0].caption and t.CONFIDENTIAL in docs[0].caption
    assert "کاربران: 3" in docs[0].caption
    assert await jobs.run_auto_backup(app, bot) == "not_due"

    # due again (interval passed) but another worker holds the lock
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    await app.redis.set(jobs.AUTO_LOCK_KEY, "other", ex=60)
    assert await jobs.run_auto_backup(app, bot, now=later) == "locked"
    await app.redis.delete(jobs.AUTO_LOCK_KEY)
    assert await jobs.run_auto_backup(app, bot, now=later) == "done"
    assert len(svc.list_backups(bdir)) == 1  # pruned to keep=1
    assert not await app.redis.exists(jobs.AUTO_LOCK_KEY)

    await app.settings.set(K.BACKUP_AUTO_ENABLED, False)
    assert await jobs.run_auto_backup(app, bot, now=later + timedelta(days=5)) == "disabled"


async def test_auto_backup_to_channel_without_send(app, bot, bdir, mock_session):
    await app.settings.set(K.BACKUP_CHAT_ID, -1001234)
    assert await jobs.run_auto_backup(app, bot) == "done"
    assert [int(d.chat_id) for d in mock_session.requests if isinstance(d, SendDocument)] == [-1001234]
    await app.settings.set(K.BACKUP_SEND, False)
    await app.settings.set(K.BACKUP_LAST_AT, None)
    assert await jobs.run_auto_backup(app, bot) == "done"
    assert len([d for d in mock_session.requests if isinstance(d, SendDocument)]) == 1


async def test_auto_backup_failure_notifies_once(app, bot, bdir, mock_session, monkeypatch):
    async def boom(*args, **kwargs):
        raise svc.BackupError("دیسک پر است", "disk full")

    monkeypatch.setattr(svc, "create_backup", boom)
    assert await jobs.run_auto_backup(app, bot) == "failed"
    assert await jobs.run_auto_backup(app, bot) == "failed"
    alerts = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "بکاپ خودکار ناموفق" in msg_text(r)]
    assert len(alerts) == 1 and "دیسک پر است" in msg_text(alerts[0])


async def test_send_size_guard(app, bot, bdir, mock_session, monkeypatch):
    info = await svc.create_backup(app, source="bot")
    monkeypatch.setattr(svc, "SEND_LIMIT", 10)
    result = await jobs.deliver(app, bot, info, [1000])
    assert result.too_big and not result.sent_to
    assert not [r for r in mock_session.requests if isinstance(r, SendDocument)]
    assert any("سقف ارسال" in msg_text(r) for r in mock_session.requests if isinstance(r, TEXT_METHODS))
