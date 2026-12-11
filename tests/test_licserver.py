"""License server (seller's bot) and online activation/check of customer bots against it."""

from __future__ import annotations

import io
import tarfile

import pytest
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select

from app.core.context import build_app
from app.db.models import BotLicenseActivation, IssuedBotLicense
from app.services import botlicense as bl
from app.services import licserver
from app.services.settings import K

BOT_ID = 123456789
ADMIN_ID = 1000


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "src"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text('__version__ = "1.0.0"\n')
    (root / "docker-compose.yml").write_text("services: {}\n")
    (root / "install.sh").write_text('#!/bin/bash\nLICENSE_SERVER=${VIPBOT_LICENSE_SERVER:-}\necho hi\n')
    (root / ".env").write_text("SECRET=1\n")
    (root / "backups").mkdir()
    (root / "backups" / "x.tar.gz").write_text("secret")
    return root


@pytest.fixture
async def server(app, source):
    app.config = app.config.model_copy(update={"source_dir": str(source), "license_public_url": "http://lic.test:8787"})
    client = TestClient(TestServer(licserver.create_web_app(app, "sellerbot")))
    await client.start_server()
    yield client
    await client.close()


@pytest.fixture
async def customer(config, session_factory, redis, queue, server):
    url = str(server.make_url("")).rstrip("/")
    app = build_app(config.model_copy(update={"license_signing_key": None, "license_server": url}),
                    session_factory, redis, queue)
    yield app
    await app.close()


async def issue(app, session, **kwargs):
    item = await bl.issue(app, session, **{"bot_id": 0, "days": 30, "deadline_days": 7, "admin_id": ADMIN_ID, **kwargs})
    await session.commit()
    return item


async def test_install_script_has_the_server_address(server, app, monkeypatch):
    # Ensure non-UTF-8 system locale (e.g. LANG=C / ascii on cPanel WSGI) still serves UTF-8 install.sh cleanly
    response = await server.get("/install")
    text = await response.text()
    assert response.status == 200 and "LICENSE_SERVER=${VIPBOT_LICENSE_SERVER:-http://lic.test:8787}" in text

    from pathlib import Path

    real_install = (Path(__file__).resolve().parents[1] / "install.sh").read_bytes()
    orig_read_text = Path.read_text

    def _ascii_default_read_text(self, encoding=None, errors=None):
        if encoding is None:
            return self.read_bytes().decode("ascii")
        return orig_read_text(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", _ascii_default_read_text)
    server_root = Path(app.config.source_dir)
    (server_root / "install.sh").write_bytes(real_install)
    resp2 = await server.get("/install")
    assert resp2.status == 200
    assert "LICENSE_SERVER=${VIPBOT_LICENSE_SERVER:-http://lic.test:8787}" in await resp2.text()


async def test_verify_and_package(server, app, session):
    response = await server.post("/api/v1/verify", json={"code": "SVL-nonsense"})
    assert response.status == 400 and (await response.json())["error"] == "invalid"
    item = await issue(app, session)
    response = await server.post("/api/v1/verify", json={"code": item.code})
    data = await response.json()
    assert data["ok"] and data["days"] == 30 and data["vendor_bot"] == "sellerbot"
    response = await server.post("/api/v1/package", json={"code": item.code})
    assert response.status == 200
    with tarfile.open(fileobj=io.BytesIO(await response.read())) as tar:
        names = tar.getnames()
    assert "SpeedVipBot/docker-compose.yml" in names and "SpeedVipBot/BUILD" in names
    assert "SpeedVipBot/.install-mode" in names
    assert not any(".env" in n or "backups" in n for n in names)  # secrets never leave the seller
    await session.refresh(item)
    assert item.downloads == 1


async def test_codes_of_other_sellers_are_unknown(server):
    from tests.conftest import TEST_SIGNING_KEY

    code, _ = bl.sign_license(TEST_SIGNING_KEY, bot_id=0, days=30, deadline_days=7)  # valid, but not issued here
    response = await server.post("/api/v1/package", json={"code": code})
    assert (await response.json())["error"] == "unknown"


async def test_activate_binds_one_bot(server, app, session):
    item = await issue(app, session)
    first = await (await server.post("/api/v1/activate", json={"code": item.code, "bot_id": 555, "username": "a_bot"})).json()
    assert first["ok"] and bl.verify_message(first["lease"])["bot_id"] == 555
    again = await (await server.post("/api/v1/activate", json={"code": item.code, "bot_id": 555})).json()
    assert again["ok"]  # the same bot may activate again (reinstall)
    other = await (await server.post("/api/v1/activate", json={"code": item.code, "bot_id": 666})).json()
    assert other["error"] == "used"
    await session.refresh(item)
    assert (item.bound_bot_id, item.bound_username) == (555, "a_bot")


async def test_revoked_code_refused(server, app, session):
    item = await issue(app, session)
    item.revoked = True
    await session.commit()
    data = await (await server.post("/api/v1/package", json={"code": item.code})).json()
    assert data["error"] == "revoked"


async def test_customer_activates_unbound_code_online_and_check_revokes(customer, app, session):
    item = await issue(app, session)
    activation = await bl.activate(customer, session, item.code, user_id=ADMIN_ID, bot_username="custbot")
    await session.commit()
    assert activation.lease and await customer.settings.get(K.BOT_VENDOR_BOT) == "sellerbot"
    assert (await bl.status(customer, fresh=True)).active
    await session.refresh(item)
    assert item.bound_bot_id == BOT_ID
    # the seller revokes it -> the next online check stops the bot
    item.revoked = True
    await session.commit()
    assert await bl.online_check(customer) is not None
    assert not (await bl.status(customer, fresh=True)).active
    check = await customer.settings.get(K.BOT_LICENSE_CHECK)
    assert check["ok"] is True


async def test_online_check_carries_website_flag(customer, app, session):
    item = await issue(app, session)
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID)
    await session.commit()
    # not enabled yet
    assert await bl.online_check(customer) is not None
    assert await customer.settings.get(K.BOT_SITE_ENABLED) is False
    # seller enables the website add-on on the bound license -> next check unlocks it
    await session.refresh(item)
    item.site_enabled = True
    await session.commit()
    data = await bl.online_check(customer)
    assert data is not None and data.get("site") is True
    assert await customer.settings.get(K.BOT_SITE_ENABLED) is True
    assert int(await customer.settings.get(K.BOT_SITE_VERIFIED_AT) or 0) > 0
    # seller turns it off -> the website locks again
    item.site_enabled = False
    await session.commit()
    await bl.online_check(customer)
    assert await customer.settings.get(K.BOT_SITE_ENABLED) is False


async def test_online_check_delivers_renewals(customer, app, session):
    item = await issue(app, session)
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID)
    await session.commit()
    end = (await bl.status(customer, fresh=True)).expires_at
    renewal = await issue(app, session, bot_id=BOT_ID, days=10, renewal=True)
    await bl.online_check(customer)
    rows = (await session.execute(select(BotLicenseActivation))).scalars().all()
    assert {r.nonce for r in rows} == {item.nonce, renewal.nonce}
    assert (await bl.status(customer, fresh=True)).expires_at == end + __import__("datetime").timedelta(days=10)


async def test_unbound_code_needs_the_server(config, session_factory, redis, queue, app, session):
    offline = build_app(config.model_copy(update={"license_signing_key": None, "license_server": None}),
                        session_factory, redis, queue)
    item = await issue(app, session)
    with pytest.raises(bl.BotLicenseError) as exc:
        await bl.activate(offline, session, item.code, user_id=ADMIN_ID)
    assert exc.value.reason == "server"
    await offline.close()


async def test_fake_server_answers_are_rejected():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    forged = bl.sign_message(Ed25519PrivateKey.generate(), {"kind": "lease", "nonce": 1, "bot_id": BOT_ID})
    with pytest.raises(bl.BotLicenseError):
        bl.verify_message(forged)


async def test_version_endpoint(server, app, session):
    item = await issue(app, session)
    data = await (await server.post("/api/v1/version", json={"code": item.code})).json()
    assert data["ok"] and len(data["build"]) == 12


async def test_version_endpoint_carries_release_notes(server, app, session):
    from app.services.settings import K

    await app.settings.set(K.UPDATE_NOTES, "قابلیت ارسال پیام به کانال\nرفع باگ وایرگارد")
    item = await issue(app, session)
    data = await (await server.post("/api/v1/version", json={"code": item.code})).json()
    assert data["ok"] and "ارسال پیام به کانال" in data["notes"]


async def test_rate_limit(server, app):
    for _ in range(licserver.RATE_LIMIT):
        await server.post("/api/v1/verify", json={"code": "x"})
    response = await server.post("/api/v1/verify", json={"code": "x"})
    assert response.status == 429


def test_installer_and_vipbot_keep_the_marker():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert licserver.INSTALL_MARKER in (root / "install.sh").read_text()
    assert IssuedBotLicense.__tablename__ == "issued_bot_licenses"


async def test_disabled_deleted_and_unreachable_license_stop_the_customer_bot(customer, app, session):
    import time

    item = await issue(app, session, days=1)
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID, bot_username="custbot")
    await session.commit()
    assert (await bl.status(customer, fresh=True)).active

    # disabled by the seller, with a reason: the bot stops and shows why
    item.revoked, item.revoke_reason = True, "پرداخت برگشت خورد"
    await session.commit()
    await bl.online_check(customer)
    status = await bl.status(customer, fresh=True)
    assert not status.active and status.reason == "revoked" and status.void_note == "پرداخت برگشت خورد"

    # enabled again: the bot works again on the next check
    item.revoked, item.revoke_reason = False, None
    await session.commit()
    await bl.online_check(customer)
    assert (await bl.status(customer, fresh=True)).active

    # deleted by the seller
    await session.delete(item)
    await session.commit()
    await bl.online_check(customer)
    status = await bl.status(customer, fresh=True)
    assert not status.active and status.reason == "deleted"

    # a new license brings it back
    fresh = await issue(app, session)
    await bl.activate(customer, session, fresh.code, user_id=ADMIN_ID)
    await session.commit()
    assert (await bl.status(customer, fresh=True)).active

    # no signed answer for longer than the grace period (server gone / blocked): the bot stops
    await customer.settings.set(K.BOT_LICENSE_VERIFIED_AT, int(time.time()) - bl.ONLINE_GRACE - 60)
    status = await bl.status(customer, fresh=True)
    assert not status.active and status.reason == "offline"
    # removing the server address does not help once the bot was activated online
    customer.config = customer.config.model_copy(update={"license_server": None})
    await customer.settings.set(K.BOT_LICENSE_SERVERS, [])
    assert (await bl.status(customer, fresh=True)).reason == "offline"


async def test_customer_learns_new_server_addresses(customer, app, session, server):
    item = await issue(app, session)
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID)
    await session.commit()
    await app.settings.set(K.LICENSE_PUBLIC_URL, "https://license.example.com")
    data = await bl.online_check(customer)
    assert "https://license.example.com" in data["servers"]
    assert (await customer.settings.get(K.BOT_LICENSE_SERVERS))[0] == "https://license.example.com"
    # the learned address does not answer: the installer's address is tried next
    assert (await bl.online_check(customer)) is not None
    assert await licserver.public_urls(app) == ["https://license.example.com", "http://lic.test:8787"]


def test_server_address_normalization():
    assert bl.normalize_server("bash <(curl -fsSL http://1.2.3.4:8787/install)") == "http://1.2.3.4:8787"
    assert bl.normalize_server("license.example.com/") == "http://license.example.com"
    assert bl.normalize_server("https://lic.example.com") == "https://lic.example.com"
    assert bl.normalize_server("not a url at all") is None
    assert licserver.with_host("http://1.2.3.4:8787", "5.6.7.8") == "http://5.6.7.8:8787"
    assert licserver.with_host("https://lic.example.com", "5.6.7.8") == "https://lic.example.com"


async def test_locked_screen_buttons(customer, app, session, mock_session):
    from app.keyboards import botlicense as kb
    from app.texts import botlicense as t

    markup = kb.activation("https://t.me/sellerbot?start=bl_1", reason="revoked", support_link="https://t.me/sellerbot")
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert t.BTN_BL_NEW in labels and t.BTN_BL_SUPPORT in labels and t.BTN_BL_EXTEND not in labels
    markup = kb.activation("https://t.me/sellerbot?start=bl_1", reason="expired", support_link="https://t.me/sellerbot")
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert labels[0] == t.BTN_BL_EXTEND and t.BTN_BL_NEW in labels
    markup = kb.activation(None, reason="offline", support_link=None)
    assert t.BTN_BL_SERVER in [b.text for row in markup.inline_keyboard for b in row]


async def test_package_ships_bytecode_not_source(server, app, session, tmp_path):
    import tarfile

    item = await issue(app, session)
    response = await server.post("/api/v1/package", json={"code": item.code})
    assert response.status == 200
    with tarfile.open(fileobj=io.BytesIO(await response.read())) as tar:
        names = tar.getnames()
        tar.extractall(tmp_path)  # noqa: S202 - our own freshly built package in a temp dir
    app_files = [n for n in names if n.startswith("SpeedVipBot/app/")]
    assert app_files, "the package has no app/ files"
    assert not any(n.endswith(".py") for n in app_files), "source .py leaked into the customer package"
    assert any(n.endswith(".pyc") for n in app_files)
    assert "SpeedVipBot/app/__init__.pyc" in names
    assert "SpeedVipBot/docker-compose.yml" in names  # non-app files stay as-is

    # the shipped bytecode is importable (same interpreter the delivered image runs)
    import importlib.util

    pyc = tmp_path / "SpeedVipBot" / "app" / "__init__.pyc"
    spec = importlib.util.spec_from_file_location("shipped_app", pyc)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.__version__ == "1.0.0"


# ---- hosted tenant: website domain + certificate, end to end -------------------------------


async def _host_tenant(app, session, item, control_dir):
    """Register the seller's side: this issued license's bot is a managed tenant on the agent."""
    from app.db.models import ManagedBot
    from app.services import managed

    app.config = app.config.model_copy(update={"control_dir": str(control_dir)})
    (control_dir / "managed").mkdir(parents=True, exist_ok=True)
    (control_dir / "agent.json").write_text("{}")  # agent installed
    mb = ManagedBot(slug="mbabc123", bot_id=BOT_ID, admin_telegram_id=ADMIN_ID, db_name="vipbot_mbabc123",
                    token_enc=app.cipher.encrypt("x"), status="running", site_enabled=True)
    session.add(mb)
    await session.commit()
    return mb


async def test_hosted_tenant_sets_its_website_domain(customer, app, session, tmp_path):
    item = await issue(app, session)
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID)
    await session.commit()
    await session.refresh(item)
    item.site_enabled = True
    await session.commit()
    mb = await _host_tenant(app, session, item, tmp_path / "ctl")

    # The tenant asks its provider to point its website at a domain.
    await bl.request_managed_site(customer, "shop.example.ir")

    await session.refresh(mb)
    assert mb.site_domain == "shop.example.ir" and mb.site_state == "pending"
    # the provider's agent got a site_set job
    import json
    jobs = list((tmp_path / "ctl" / "managed" / "jobs").glob("*.json"))
    assert jobs, "no job queued for the agent"
    job = json.loads(jobs[0].read_text())
    assert job["action"] == "site_set" and job["domain"] == "shop.example.ir"


async def test_hosted_tenant_without_site_license_is_refused(customer, app, session, tmp_path):
    item = await issue(app, session)  # issued with the add-on...
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID)
    await session.commit()
    await session.refresh(item)
    item.site_enabled = False  # ...but the seller turned it off
    await session.commit()
    await _host_tenant(app, session, item, tmp_path / "ctl")

    with pytest.raises(bl.BotLicenseError) as exc:
        await bl.request_managed_site(customer, "shop.example.ir")
    assert exc.value.reason == "site_not_enabled"


async def test_hosted_tenant_bad_domain_is_refused(customer, app, session, tmp_path):
    item = await issue(app, session)
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID)
    await session.commit()
    await session.refresh(item)
    item.site_enabled = True
    await session.commit()
    await _host_tenant(app, session, item, tmp_path / "ctl")

    with pytest.raises(bl.BotLicenseError) as exc:
        await bl.request_managed_site(customer, "not a domain")
    assert exc.value.reason == "bad_domain"


async def test_check_carries_the_site_state_and_server_ip_to_the_tenant(customer, app, session, tmp_path):
    item = await issue(app, session)
    await bl.activate(customer, session, item.code, user_id=ADMIN_ID)
    await session.commit()
    await session.refresh(item)
    item.site_enabled = True
    await session.commit()
    mb = await _host_tenant(app, session, item, tmp_path / "ctl")
    mb.site_domain, mb.site_state = "shop.example.ir", "ok"
    await session.commit()
    await app.settings.set(K.LICENSE_DETECTED_IP, "203.0.113.9")

    data = await bl.online_check(customer)
    assert data is not None
    assert data.get("site_domain") == "shop.example.ir" and data.get("site_state") == "ok"
    assert data.get("server_ip") == "203.0.113.9"
    # the tenant bot stored them for its own Website screen
    assert await customer.settings.get(K.MANAGED_SITE_DOMAIN) == "shop.example.ir"
    assert await customer.settings.get(K.MANAGED_SITE_STATE) == "ok"
    assert await customer.settings.get(K.MANAGED_SITE_SERVER_IP) == "203.0.113.9"
