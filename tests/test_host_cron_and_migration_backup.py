"""Phase 2 tests: HTTP Cron tick (/cron/tick) and cross-compatible SQLite <-> PostgreSQL backup/restore."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import select

from app.bot_setup import create_bot, create_dispatcher
from app.config import Settings
from app.core.context import build_app
from app.core.runtime import close_runtime, resolve_runtime
from app.core.security import Cipher
from app.db.enums import BroadcastStatus, ProductKind, ServiceStatus
from app.db.models import Broadcast, Category, Panel, Product, Service, User, VpnAccount
from app.services import backup as backup_svc
from app.services import host_cron
from app.services.settings import K
from app.web_host import HostApplication
from tests.conftest import TEST_PRIVATE
from tests.tg import MockSession


def _detach_routers() -> None:
    from app.handlers import get_routers

    for router in get_routers():
        router._parent_router = None


def _sqlite_config(tmp_path: Path, **extra) -> Settings:
    params = dict(
        _env_file=None,
        bot_token="123456789:AAEexampleTokenForTestsOnly0123456789",
        admin_ids="1000",
        secret_key=Fernet.generate_key().decode(),
        sqlite_path=str(tmp_path / "speedit.db"),
        backup_dir=str(tmp_path / "backups"),
        redis_host="",
        db_backend="sqlite",
        redis_mode="db",
    )
    params.update(extra)
    return Settings(**params)


async def test_cron_tick_auth_lock_cadence_and_broadcast_on_host(tmp_path):
    _detach_routers()
    cfg = _sqlite_config(tmp_path, license_signing_key=TEST_PRIVATE)
    info = await resolve_runtime(cfg, for_http_host=True)
    session = MockSession()
    app = build_app(cfg, info.session_factory, info.redis, info.queue)
    bot = create_bot(app, session=session)
    dp = create_dispatcher(app, info.storage)
    host = HostApplication(config=cfg, runtime=info, app=app, bot=bot, dp=dp, vendor_bot="SpeediTBot")
    try:
        # 1) Wrong/missing secret rejected
        st_bad, _, _ = await host.handle_http(method="GET", path="/cron/tick", query="key=nope")
        assert st_bad == 403

        # 2) Valid tick while a broadcast is QUEUED executes it without Redis/arq
        async with info.session_factory() as s:
            u = User(id=8101, username="hostuser", full_name="کاربر هاست", is_banned=False)
            s.add(u)
            await s.flush()
            bc = Broadcast(
                admin_id=1000,
                from_chat_id=1000,
                message_id=55,
                status=BroadcastStatus.QUEUED.value,
                total=1,
            )
            s.add(bc)
            await s.commit()
            bc_id = bc.id

        st_ok, _, raw = await host.handle_http(
            method="GET",
            path="/cron/tick",
            query=f"key={cfg.resolved_cron_secret}",
        )
        assert st_ok == 200
        payload = json.loads(raw)
        assert payload["ok"] is True and payload["busy"] is False
        assert "broadcast_chunk" in payload["ran"]
        assert "force_join" in payload["ran"]

        async with info.session_factory() as s:
            bc_after = await s.get(Broadcast, bc_id)
            assert bc_after is not None and bc_after.status == BroadcastStatus.DONE.value
            assert bc_after.sent == 1

        status = await host_cron.last_cron_status(app)
        assert status is not None and "broadcast_chunk" in status["ran"]

        # 3) Immediate second tick respects cadences (5m/15m tasks do NOT re-run right away)
        st2, _, raw2 = await host.handle_http(
            method="POST",
            path="/cron/tick",
            headers={"X-Cron-Secret": cfg.resolved_cron_secret},
        )
        assert st2 == 200
        ran2 = json.loads(raw2)["ran"]
        assert "vpn_sync" not in ran2 and "expire_invoices" not in ran2

        # 4) Lock contention returns busy=True cleanly
        await info.redis.set(host_cron.LOCK_KEY, "1", ex=30)
        try:
            busy_res = await host_cron.run_cron_tick(app, bot, force=True)
            assert busy_res["busy"] is True and busy_res["ran"] == []
        finally:
            await info.redis.delete(host_cron.LOCK_KEY)
    finally:
        await host.close()


async def test_cron_gates_licensed_jobs_when_unlicensed(tmp_path):
    cfg = _sqlite_config(tmp_path, license_signing_key=None)  # explicitly non-vendor & unlicensed
    info = await resolve_runtime(cfg, for_http_host=True)
    session = MockSession()
    app = build_app(cfg, info.session_factory, info.redis, info.queue)
    bot = create_bot(app, session=session)
    try:
        res = await host_cron.run_cron_tick(app, bot, force=True)
        assert res["ok"] is True
        assert "force_join:unlicensed" in res["skipped"]
        assert "diagnostics" in res["ran"]
    finally:
        await bot.session.close()
        await app.close()
        await close_runtime(info)


async def test_cross_database_backup_restore_sqlite_to_postgres_and_back(tmp_path, session_factory, config, redis):
    # Step A: Create data on SQLite (with encrypted secrets, JSON, empty string "", NULL, FK)
    sqlite_key = Fernet.generate_key().decode()
    sqlite_cfg = _sqlite_config(tmp_path / "sq", secret_key=sqlite_key)
    sq_info = await resolve_runtime(sqlite_cfg, for_http_host=True)
    sq_app = build_app(sqlite_cfg, sq_info.session_factory, sq_info.redis, None)
    try:
        await sq_app.settings.set(K.ZARINPAL_MERCHANT, "zp-secret-123")
        async with sq_info.session_factory() as s:
            inviter = User(id=9001, username=None, full_name="", balance=125_000)
            buyer = User(id=9002, username="buyer2", full_name="سارا رضایی", balance=50_000, referred_by=9001)
            panel = Panel(
                name="پنل اصلی",
                type="marzban",
                base_url="https://panel.example.com",
                username="admin",
                password_enc=sq_app.cipher.encrypt("super-panel-pass"),
                sub_url="https://sub.example.com",
            )
            cat = Category(kind=ProductKind.VPN.value, title="ویژه", icon="💎")
            s.add_all([inviter, buyer, panel, cat])
            await s.flush()
            prod = Product(kind=ProductKind.VPN.value, category_id=cat.id, title="۲۰ گیگ", price=80_000, data_gb=20, days=30)
            s.add(prod)
            await s.flush()
            srv = Service(
                user_id=9002,
                kind=ProductKind.VPN.value,
                product_id=prod.id,
                title="sara1 · ۲۰ گیگ",
                status=ServiceStatus.ACTIVE.value,
                price=80_000,
                expires_at=datetime.now(timezone.utc) + timedelta(days=20),
                reminders_sent=[3, 1],
            )
            s.add(srv)
            await s.flush()
            acc = VpnAccount(
                service_id=srv.id,
                panel_id=panel.id,
                username="sara1",
                data_limit_gb=20,
                days=30,
                links=["vless://1", "vless://2"],
            )
            s.add(acc)
            await s.commit()

        sq_backup = await backup_svc.create_backup(sq_app, source="bot")
        assert sq_backup.path.is_file() and sq_backup.rows > 0
    finally:
        await sq_app.close()
        await close_runtime(sq_info)

    # Step B: Restore SQLite backup into PostgreSQL (using a DIFFERENT secret_key!)
    pg_cfg = Settings(
        _env_file=None,
        bot_token=config.bot_token.get_secret_value(),
        admin_ids=",".join(str(x) for x in sorted(config.admin_ids)),
        postgres_host=config.postgres_host,
        postgres_port=config.postgres_port,
        postgres_db=config.postgres_db,
        postgres_user=config.postgres_user,
        postgres_password=config.postgres_password.get_secret_value(),
        redis_host=config.redis_host,
        redis_port=config.redis_port,
        secret_key=Fernet.generate_key().decode(),
        backup_dir=str(tmp_path / "pg_backups"),
        license_signing_key=TEST_PRIVATE,
    )
    pg_app = build_app(pg_cfg, session_factory, redis, None)
    try:
        report_to_pg = await backup_svc.restore_backup(pg_app, sq_backup.path, safety_backup=False)
        assert report_to_pg.rows >= 6
        assert report_to_pg.reencrypted >= 2  # panel password + zarinpal merchant re-encrypted!

        async with session_factory() as s:
            u1 = await s.get(User, 9001)
            u2 = await s.get(User, 9002)
            assert u1 is not None and u1.username is None and u1.full_name == "" and u1.balance == 125_000
            assert u2 is not None and u2.referred_by == 9001 and u2.full_name == "سارا رضایی"
            p = (await s.execute(select(Panel))).scalar_one()
            assert pg_app.cipher.decrypt(p.password_enc) == "super-panel-pass"
            acc = (await s.execute(select(VpnAccount))).scalar_one()
            assert acc.links == ["vless://1", "vless://2"]
            assert await pg_app.settings.get(K.ZARINPAL_MERCHANT) == "zp-secret-123"

        # Step C: Now create a PostgreSQL backup and restore it back into a fresh SQLite host DB!
        pg_backup = await backup_svc.create_backup(pg_app, source="bot")
    finally:
        await pg_app.close()
        await session_factory.kw["bind"].dispose()

    sqlite_cfg2 = _sqlite_config(tmp_path / "sq2", secret_key=Fernet.generate_key().decode())
    sq2_info = await resolve_runtime(sqlite_cfg2, for_http_host=True)
    sq2_app = build_app(sqlite_cfg2, sq2_info.session_factory, sq2_info.redis, None)
    try:
        report_to_sq = await backup_svc.restore_backup(sq2_app, pg_backup.path, safety_backup=False)
        assert report_to_sq.reencrypted >= 2
        async with sq2_info.session_factory() as s:
            u1 = await s.get(User, 9001)
            u2 = await s.get(User, 9002)
            assert u1 is not None and u1.username is None and u1.full_name == "" and u1.balance == 125_000
            assert u2 is not None and u2.referred_by == 9001 and u2.full_name == "سارا رضایی"
            p = (await s.execute(select(Panel))).scalar_one()
            assert sq2_app.cipher.decrypt(p.password_enc) == "super-panel-pass"
            srv = (await s.execute(select(Service))).scalar_one()
            assert srv.expires_at is not None and srv.expires_at.tzinfo == timezone.utc
            assert srv.reminders_sent == [3, 1]
            assert await sq2_app.settings.get(K.ZARINPAL_MERCHANT) == "zp-secret-123"
    finally:
        await sq2_app.close()
        await close_runtime(sq2_info)
