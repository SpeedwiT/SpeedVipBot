"""Admin «وب‌سایت» section: the screen must render with valid (escaped) HTML.

Regression: the seller install command is `bash <(curl ... )`; the `<(` must be HTML-escaped or
Telegram rejects the message and the button appears to do nothing.
"""

from __future__ import annotations

import pytest

from app.keyboards.common import AdminCB
from app.services import licserver
from app.services.settings import K


@pytest.fixture(autouse=True)
def _public_url(app):
    # Make install_command return the `bash <(curl ...)` form (as on a real seller server).
    app.config = app.config.model_copy(update={"license_public_url": "https://license.example.ir:8787"})
    licserver._public[id(app)] = "https://license.example.ir:8787"
    yield
    licserver._public.pop(id(app), None)


async def test_website_section_opens_with_escaped_html(admin):
    await admin.click_data(AdminCB(section="website"))
    text = admin.texts()[-1]
    # The screen rendered and shows the management header.
    assert "وب‌سایت" in text
    # The install command is present but HTML-escaped (no raw "<(" that Telegram would reject).
    assert "<(" not in text
    assert "bash" in text and "&lt;(" in text


async def test_website_admin_code_screen_has_no_raw_angle(admin, app):
    await admin.click_data(AdminCB(section="website"))
    await admin.click_data("web:code")      # open the admin-code prompt (sets the FSM state)
    await admin.click_data("web:gencode")   # generate a code
    text = admin.texts()[-1]
    assert "<site>" not in text  # the old buggy placeholder is gone
    code = await app.settings.get(K.SITE_ADMIN_CODE)
    assert code and len(code) >= 6


# ---- the TLS certificate the host reports back --------------------------------------------


def _web_status(control, *, state: str, message: str) -> None:
    import json

    (control / "status.json").write_text(json.dumps({
        "id": "w1", "action": "web", "state": state, "mode": "git",
        "current": "", "latest": "", "changes": "", "message": message,
        "at": "2026-11-13T10:00:00Z",
    }))


@pytest.fixture
def host(app, tmp_path):
    """A server with the host agent installed, as a licensed customer's own server has."""
    control = tmp_path / "control"
    control.mkdir()
    (control / "agent.json").write_text("{}")
    app.config = app.config.model_copy(update={"control_dir": str(control), "source_dir": str(tmp_path)})
    return control


@pytest.mark.parametrize(
    "message, expected, unexpected",
    [
        ("https://shop.ir\ncert=ok issuer=R11 until=Feb 10 12:00:00 2027 GMT", "گواهی فعال است", "گرفته نشد"),
        ("https://shop.ir\ncert=none reason=could not get certificate", "گواهی گرفته نشد", "گواهی فعال"),
        ("https://shop.ir\ncert=internal", "گواهی معتبر صادر نشده", "گواهی فعال"),
        ("https://shop.ir\ncert=tunnel", "تونل کلادفلر", "گرفته نشد"),
        ("https://shop.ir\ncert=foreign issuer=R11", "پورت ۴۴۳ این سرور در اختیار برنامه‌ی دیگری", "گواهی فعال است"),
    ],
)
async def test_certificate_state_is_shown_on_the_website_screen(admin, app, host, message, expected, unexpected):
    await app.settings.set(K.BOT_SITE_ENABLED, True)
    _web_status(host, state="done", message=message)
    await admin.click_data(AdminCB(section="website"))
    text = admin.texts()[-1]
    assert expected in text and unexpected not in text


async def test_a_failed_certificate_names_the_reason_and_what_to_check(admin, app, host):
    await app.settings.set(K.BOT_SITE_ENABLED, True)
    _web_status(host, state="done", message="https://shop.ir\ncert=none reason=no solvers available for remaining challenges")
    await admin.click_data(AdminCB(section="website"))
    text = admin.texts()[-1]
    assert "no solvers available" in text          # what the server actually said
    assert "رکورد A" in text and "پورت ۸۰ یا ۴۴۳" in text  # and what to check, in order


async def test_a_failed_web_command_is_reported_not_swallowed(admin, app, host):
    await app.settings.set(K.BOT_SITE_ENABLED, True)
    _web_status(host, state="failed", message="http://1.2.3.4:8080\ncert=none\nPort 443 is already in use")
    await admin.click_data(AdminCB(section="website"))
    text = admin.texts()[-1]
    assert "عملیات روی سرور ناموفق بود" in text and "Port 443 is already in use" in text


async def test_check_certificate_button_asks_the_host(admin, app, host):
    await app.settings.set(K.BOT_SITE_ENABLED, True)
    await admin.click_data(AdminCB(section="website"))
    from app.texts import website as wt

    await admin.click(wt.BTN_CERT)
    assert "بررسی گواهی" in admin.texts()[-1]
    import json

    request = json.loads((host / "request.json").read_text())
    assert request["action"] == "web" and request["webcmd"] == "cert"


def test_cert_line_parsing():
    from app.services.updater import parse_cert_line

    ok = parse_cert_line("https://x\ncert=ok issuer=Let's Encrypt R11 until=Feb 10 12:00:00 2027 GMT")
    assert ok.state == "ok" and ok.issuer == "Let's Encrypt R11" and "2027" in ok.until
    assert ok.working

    bad = parse_cert_line("cert=none reason=could not get certificate: timed out")
    assert bad.state == "none" and bad.reason == "could not get certificate: timed out"
    assert not bad.working and bad.known

    foreign = parse_cert_line("https://x\ncert=foreign issuer=Let's Encrypt R11")
    assert foreign.state == "foreign" and foreign.known and not foreign.working

    assert not parse_cert_line("just an address").known


# ---- hosted (managed) tenant: its own website screen --------------------------------------


@pytest.fixture
def managed_tenant(app, monkeypatch):
    """Make this test app a hosted tenant: managed, not a vendor, with an active license."""
    from app.services import botlicense as bl

    app.config = app.config.model_copy(update={"managed": True, "license_signing_key": None})

    async def active_status(_app, *, fresh=False):
        return bl.Status(active=True, vendor=False, permanent=True)

    monkeypatch.setattr(bl, "status", active_status)
    return app


async def test_managed_tenant_screen_shows_server_ip_and_steps(admin, app, managed_tenant):
    await app.settings.set(K.BOT_SITE_ENABLED, True)
    await app.settings.set(K.MANAGED_SITE_SERVER_IP, "203.0.113.9")
    await admin.click_data(AdminCB(section="website"))
    text = admin.texts()[-1]
    assert "203.0.113.9" in text            # the IP for the A record
    assert "رکورد" in text and "A" in text   # step-by-step instructions
    from app.texts import website as wt
    labels = [b.text for row in admin.screen().markup.inline_keyboard for b in row]
    assert wt.BTN_MANAGED_DOMAIN in labels


async def test_managed_tenant_sets_a_domain(admin, app, managed_tenant, monkeypatch):
    from app.services import botlicense as bl

    await app.settings.set(K.BOT_SITE_ENABLED, True)
    await app.settings.set(K.MANAGED_SITE_SERVER_IP, "203.0.113.9")
    sent = {}

    async def fake_request(_app, domain):
        sent["domain"] = domain

    monkeypatch.setattr(bl, "request_managed_site", fake_request)

    from app.texts import website as wt
    await admin.click_data(AdminCB(section="website"))
    await admin.click(wt.BTN_MANAGED_DOMAIN)
    await admin.send("https://Shop.Example.IR/")
    assert sent["domain"] == "shop.example.ir"           # normalized
    assert await app.settings.get(K.MANAGED_SITE_DOMAIN) == "shop.example.ir"
    assert await app.settings.get(K.MANAGED_SITE_STATE) == "pending"
    assert "ارسال شد" in admin.texts()[-1]


async def test_managed_tenant_shows_cert_states(admin, app, managed_tenant):
    await app.settings.set(K.BOT_SITE_ENABLED, True)
    await app.settings.set(K.MANAGED_SITE_SERVER_IP, "203.0.113.9")
    await app.settings.set(K.MANAGED_SITE_DOMAIN, "shop.example.ir")

    await app.settings.set(K.MANAGED_SITE_STATE, "ok")
    await admin.click_data(AdminCB(section="website"))
    assert "گواهی فعال است" in admin.texts()[-1]

    await app.settings.set(K.MANAGED_SITE_STATE, "none")
    await admin.click_data(AdminCB(section="website"))
    text = admin.texts()[-1]
    assert "گواهی گرفته نشد" in text and "رکورد A" in text  # failure + what to check

    await app.settings.set(K.MANAGED_SITE_STATE, "pending")
    await admin.click_data(AdminCB(section="website"))
    assert "در حال گرفتن گواهی" in admin.texts()[-1]


async def test_managed_tenant_bad_domain_is_rejected(admin, app, managed_tenant):
    await app.settings.set(K.BOT_SITE_ENABLED, True)
    await app.settings.set(K.MANAGED_SITE_SERVER_IP, "203.0.113.9")
    from app.texts import website as wt
    await admin.click_data(AdminCB(section="website"))
    await admin.click(wt.BTN_MANAGED_DOMAIN)
    await admin.send("not a domain")
    assert wt.BAD_DOMAIN in admin.texts()[-1]


async def test_dns_mode_for_busy_ports(admin, app, host):
    """With 80/443 busy, the owner sets a DNS-01 domain: the job carries domain+port and the CF token."""
    import json

    from app.texts import website as wt

    await app.settings.set(K.BOT_SITE_ENABLED, True)
    # vendor bot has the agent; make it a non-managed owner with the agent installed (host fixture)
    await admin.click_data(AdminCB(section="website"))
    # open the DNS flow
    from app.keyboards.common import AdminCB as _A  # noqa
    await admin.click_data("web:setdns")
    await admin.send("shop.example.com")
    await admin.send("cf-token-abcdef:ghijkl")
    await admin.send("2083")

    job = json.loads((host / "request.json").read_text())
    assert job["action"] == "web" and job["webcmd"] == "dns"
    assert job["webarg"] == "shop.example.com 2083"
    assert job["webtoken"] == "cf-token-abcdef:ghijkl"
