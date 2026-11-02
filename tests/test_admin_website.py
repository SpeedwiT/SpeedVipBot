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
