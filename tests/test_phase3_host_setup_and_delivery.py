"""Phase 3 tests: Host ZIP builder, /setup Web Wizard (Vendor + Customer + Backup restore), and Bot Host/Linux UI."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from urllib.parse import quote

from aiogram.methods import SendDocument
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.bot_setup import create_bot, create_dispatcher
from app.config import Settings
from app.core.context import build_app
from app.core.runtime import close_runtime, resolve_runtime
from app.db.models import BotLicensePlan, IssuedBotLicense, Panel, User
from app.handlers.admin import backup as backup_handler
from app.keyboards import botlicense as bl_kb
from app.keyboards.common import AdminCB, MenuCB
from app.services import backup as backup_svc
from app.services import botlicense as bl
from app.services.host_package import build_host_zip
from app.setup_wizard import handle_setup_http, is_setup_locked
from app.texts import backup as bk_texts
from app.texts import botlicense as bl_texts
from app.web_host import HostApplication
from tests.conftest import ADMIN_ID, TEST_PRIVATE, USER_ID
from tests.factories import make_user
from tests.tg import MockSession


def _detach_routers() -> None:
    from app.handlers import get_routers

    for router in get_routers():
        router._parent_router = None


def _multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes]]) -> tuple[dict[str, str], bytes]:
    boundary = "----SpeediTBoundary123456"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
        )
    for k, (fname, data) in files.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
            + data
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    return {"Content-Type": f"multipart/form-data; boundary={boundary}"}, body


def test_build_host_zip_excludes_secrets_and_embeds_bootstrap():
    raw_zip = build_host_zip(
        Path("/app"),
        bootstrap={"license_server": "https://bot.example.com/license", "license_code": "SVL-ABC", "vendor_bot": "SBot"},
    )
    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        names = set(zf.namelist())
        assert "passenger_wsgi.py" in names
        assert "requirements.txt" in names
        assert "app/main.py" in names
        assert "bootstrap.json" in names
        assert ".env" not in names
        boot = json.loads(zf.read("bootstrap.json"))
        assert boot == {"license_server": "https://bot.example.com/license", "license_code": "SVL-ABC", "vendor_bot": "SBot"}


async def test_licserver_serves_host_package_zip_with_bootstrap(tmp_path):
    _detach_routers()
    cfg = Settings(
        _env_file=None,
        bot_token="123456789:AAEexampleTokenForTestsOnly0123456789",
        admin_ids="1000",
        secret_key=Fernet.generate_key().decode(),
        sqlite_path=str(tmp_path / "speedit.db"),
        redis_host="",
        db_backend="sqlite",
        redis_mode="db",
        license_signing_key=TEST_PRIVATE,
        source_dir="/app",
    )
    info = await resolve_runtime(cfg, for_http_host=True)
    app = build_app(cfg, info.session_factory, info.redis, None)
    bot = create_bot(app, session=MockSession())
    dp = create_dispatcher(app, info.storage)
    host = HostApplication(config=cfg, runtime=info, app=app, bot=bot, dp=dp, vendor_bot="SpeediTBot")
    try:
        async with info.session_factory() as s:
            issued = await bl.issue(app, s, bot_id=0, days=30, deadline_days=7, admin_id=ADMIN_ID)
            await s.commit()

        st_bad, _, _ = await host.handle_http(method="GET", path="/license/host-package.zip", query="code=BAD")
        assert st_bad == 400

        st_ok, hdrs, body = await host.handle_http(
            method="GET",
            path="/license/host-package.zip",
            query=f"code={quote(issued.code, safe='')}",
            headers={"Host": "seller.example.com"},
            scheme="https",
        )
        assert st_ok == 200
        assert dict(hdrs).get("Content-Type") == "application/zip"
        with zipfile.ZipFile(io.BytesIO(body), "r") as zf:
            boot = json.loads(zf.read("bootstrap.json"))
            assert boot["license_code"] == issued.code
            assert boot["license_server"] == "https://seller.example.com/license"
            assert boot["vendor_bot"] == "SpeediTBot"

        async with info.session_factory() as s:
            refreshed = await s.get(IssuedBotLicense, issued.id)
            assert refreshed is not None and refreshed.downloads == 1
    finally:
        await host.close()


async def test_setup_wizard_customer_and_security_lock(tmp_path):
    root = tmp_path / "host_customer"
    root.mkdir()
    (root / "bootstrap.json").write_text(
        json.dumps({"license_server": "https://seller.example.com/license", "license_code": ""}),
        encoding="utf-8",
    )

    st_get, _, html_raw = await handle_setup_http(
        root, method="GET", path="/setup", scheme="https", host="shop.example.com"
    )
    html_text = html_raw.decode("utf-8")
    assert st_get == 200
    assert "https://seller.example.com/license" in html_text
    # GitHub fields must only appear inside vendorBox, NEVER in customer Section 4 (#sec-mig)
    assert html_text.index('name="github_repo"') < html_text.index('id="sec-mig"')
    assert "id=\"customerUpdateInfo\"" in html_text

    st_probe, _, probe_raw = await handle_setup_http(
        root,
        method="POST",
        path="/setup/probe",
        headers={"Content-Type": "application/json"},
        body=json.dumps({"postgres_password": "", "redis_host": ""}).encode(),
    )
    assert st_probe == 200 and "SQLite" in json.loads(probe_raw)["postgres"]["message"]

    # Install as customer on auto SQLite + DbRedis (inherits bootstrap license_server, ignores github_*)
    st_inst, _, inst_raw = await handle_setup_http(
        root,
        method="POST",
        path="/setup/install",
        headers={"Content-Type": "application/json"},
        body=json.dumps(
            {
                "role": "customer",
                "bot_token": "987654321:AAEexampleCustomerToken01234567890",
                "admin_ids": "2001",
                "webhook_base_url": "https://shop.example.com",
                "github_repo": "ignored/for-customer",
                "github_token": "ghp_ignored",
            }
        ).encode(),
        skip_network_checks=True,
    )
    assert st_inst == 200
    data = json.loads(inst_raw)
    assert data["ok"] is True
    assert data["db_backend"] == "sqlite" and data["redis_backend"] == "db"
    assert "/cron/tick?key=" in data["cron_command"]
    assert is_setup_locked(root) is True
    assert not (root / "bootstrap.json").exists()
    env_text = (root / ".env").read_text(encoding="utf-8")
    assert "LICENSE_SERVER=https://seller.example.com/license" in env_text
    assert "GITHUB_REPO" not in env_text and "GITHUB_TOKEN" not in env_text
    assert (root / ".install-mode").read_text(encoding="utf-8").strip() == "package"
    assert (root / "tmp" / "restart.txt").is_file()
    assert (root / "data" / "speedit.db").is_file()

    # Further setup requests MUST be refused cleanly (403)
    st_locked, _, _ = await handle_setup_http(root, method="GET", path="/setup")
    assert st_locked == 403


async def test_setup_wizard_vendor_with_key_file_and_postgres_backup_migration(
    tmp_path, session_factory, config, redis, monkeypatch
):
    # Create a real PostgreSQL backup first (simulating migrating from Linux VPS -> cPanel host!)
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
        backup_dir=str(tmp_path / "pg_bk"),
        license_signing_key=TEST_PRIVATE,
    )
    pg_app = build_app(pg_cfg, session_factory, redis, None)
    try:
        async with session_factory() as s:
            s.add(User(id=9501, username="migrated", full_name="کاربر مهاجرتی", balance=333_000))
            s.add(
                Panel(
                    name="پنل منتقل‌شده",
                    type="marzban",
                    base_url="https://vpn.example.com",
                    username="adm",
                    password_enc=pg_app.cipher.encrypt("mig-pass-99"),
                )
            )
            await s.commit()
        bk = await backup_svc.create_backup(pg_app, source="bot")
        backup_bytes = bk.path.read_bytes()
    finally:
        await pg_app.close()

    # Now upload both signing_key_file + backup_file in multipart POST /setup/install
    root = tmp_path / "host_vendor"
    root.mkdir()
    hdrs, body = _multipart(
        fields={
            "role": "vendor",
            "bot_token": "123456789:AAEexampleTokenForTestsOnly0123456789",
            "admin_ids": "1000",
            "webhook_base_url": "https://vendor.example.com",
        },
        files={
            "signing_key_file": ("vendor.key", TEST_PRIVATE.encode("utf-8")),
            "backup_file": (bk.name, backup_bytes),
        },
    )
    st, _, raw = await handle_setup_http(
        root,
        method="POST",
        path="/setup/install",
        headers=hdrs,
        body=body,
        skip_network_checks=True,
    )
    assert st == 200
    res = json.loads(raw)
    assert res["ok"] is True and res["role"] == "vendor"
    assert res["license_url"] == "https://vendor.example.com/license"
    assert res["restored_rows"] >= 2

    # Boot HostApplication from written .env & verify restored + re-encrypted data!
    for env_key in ("BOT_TOKEN", "ADMIN_IDS", "SECRET_KEY", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB",
                    "POSTGRES_USER", "POSTGRES_PASSWORD", "REDIS_HOST", "REDIS_PORT", "REDIS_DB", "LICENSE_SIGNING_KEY"):
        monkeypatch.delenv(env_key, raising=False)
    env_cfg = Settings(_env_file=str(root / ".env"))
    info = await resolve_runtime(env_cfg, for_http_host=True)
    _detach_routers()
    app = build_app(env_cfg, info.session_factory, info.redis, None)
    bot = create_bot(app, session=MockSession())
    dp = create_dispatcher(app, info.storage)
    host = HostApplication(config=env_cfg, runtime=info, app=app, bot=bot, dp=dp, vendor_bot="VendorBot")
    try:
        async with info.session_factory() as s:
            u = await s.get(User, 9501)
            assert u is not None and u.balance == 333_000 and u.full_name == "کاربر مهاجرتی"
            p = (await s.execute(select(Panel))).scalar_one()
            assert app.cipher.decrypt(p.password_enc) == "mig-pass-99"

        # /setup must also be blocked on the running HostApplication
        st_lock, _, _ = await host.handle_http(method="GET", path="/setup")
        assert st_lock == 403
    finally:
        await host.close()


async def test_botshop_and_vendor_host_vs_linux_choice_and_zip_delivery(tg, admin, session, app):
    from app.db.models import Service
    from app.keyboards.common import ServiceCB

    app.config.source_dir = "/app"
    session.add(BotLicensePlan(title="طلایی", days=30, price=200_000))
    await session.commit()
    await make_user(session, USER_ID, balance=500_000)

    # Buyer purchases bot license -> offered Host (cPanel) vs Linux choices immediately
    await tg.send("/start")
    await tg.click(bl_texts.BTN_SHOP_MENU)
    await tg.click("طلایی")
    await tg.click(bl_texts.BTN_SHOP_PAY)
    screen = tg.screen()
    assert bl_texts.BTN_SVC_HOST_GUIDE in screen.labels()
    assert bl_texts.BTN_INSTALL_SELF in screen.labels()

    # Pick Host (cPanel) -> sees cPanel guide + clicks Download Host ZIP
    await tg.click(bl_texts.BTN_SVC_HOST_GUIDE)
    assert "Setup Python App" in tg.screen().text
    assert "passenger_wsgi.py" in tg.screen().text
    await tg.click(bl_texts.BTN_DOWNLOAD_HOST_ZIP)

    docs = tg.sent(SendDocument, chat_id=USER_ID)
    assert len(docs) == 1
    assert docs[0].document.filename == "SpeediT-Host.zip"
    with zipfile.ZipFile(io.BytesIO(docs[0].document.data), "r") as zf:
        boot = json.loads(zf.read("bootstrap.json"))
        issued = (await session.execute(select(IssuedBotLicense))).scalar_one()
        assert boot["license_code"] == issued.code
        assert issued.downloads == 1

    # Also test Vendor panel hostpkg delivery & zero-terminal Migration UI
    await admin.send("/start")
    await admin.click_data(bl_kb.VdCB(action="card", id=issued.id))
    assert bl_texts.BTN_DOWNLOAD_HOST_ZIP in admin.screen().labels()
    await admin.click(bl_texts.BTN_DOWNLOAD_HOST_ZIP)
    assert len(tg.sent(SendDocument, chat_id=ADMIN_ID)) == 1

    await admin.click_data(AdminCB(section="backup"))
    await admin.click(bk_texts.BTN_MIGRATE)
    assert bk_texts.BTN_MIG_TO_HOST in admin.screen().labels()
    assert bk_texts.BTN_MIG_TO_LINUX in admin.screen().labels()
    await admin.click(bk_texts.BTN_MIG_TO_HOST)
    assert "Setup Python App" in admin.screen().text
    await admin.click(bk_texts.BTN_MIG_HOST_ZIP)
    assert len(tg.sent(SendDocument, chat_id=ADMIN_ID)) == 2
