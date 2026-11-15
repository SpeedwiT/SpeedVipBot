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

    assert not parse_cert_line("just an address").known
