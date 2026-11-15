"""Turning main-menu buttons on/off, and the full-restart button (both via the host agent)."""

from __future__ import annotations

from app.keyboards.common import AdminCB, MenuCB, MenuToggleCB, RestartCB
from app.services import menu_items
from app.services.settings import K
from app.texts import admin as t
from app.texts import common


async def test_owner_hides_a_main_menu_button(admin, tg, app):
    await tg.send("/start")
    assert common.BTN_WALLET in tg.screen().labels()

    await admin.send("/start")
    await admin.click_data(AdminCB(section="menu"))
    assert "دکمه‌های منوی اصلی" in admin.screen().text
    await admin.click_data(MenuToggleCB(key="wallet"))
    assert "wallet" in await menu_items.disabled(app)

    await tg.send("/start")
    assert common.BTN_WALLET not in tg.screen().labels()
    # a stale wallet button no longer works for the user
    await tg.click_data(MenuCB(action="wallet"))
    assert common.MENU_ITEM_OFF in tg.alerts()
    assert common.BTN_WALLET not in tg.screen().labels()  # bounced back to the menu

    # back on
    await admin.click_data(MenuToggleCB(key="wallet"))
    await tg.send("/start")
    assert common.BTN_WALLET in tg.screen().labels()


async def test_disabled_button_still_open_for_admins(admin, app):
    await app.settings.set(K.MENU_DISABLED, ["wallet"])
    await admin.send("/start")
    await admin.click_data(MenuCB(action="wallet"))
    assert common.MENU_ITEM_OFF not in admin.alerts()  # admins are not blocked


async def test_full_restart_needs_the_agent(admin, app, tmp_path):
    app.config = app.config.model_copy(update={"control_dir": str(tmp_path)})
    await admin.send("/start")
    await admin.click_data(AdminCB(section="restart"))
    assert "ریستارت کامل" in admin.screen().text
    await admin.click_data(RestartCB(do="all"))
    assert "دستیار سرور نصب نیست" in admin.screen().text

    (tmp_path / "agent.json").write_text("{}")
    await admin.click_data(RestartCB(do="all"))
    assert t.RESTART_SENT[:20] in admin.screen().text
    import json

    request = json.loads((tmp_path / "request.json").read_text())
    assert request["action"] == "restart" and request["target"] == "all"


def test_virtual_services_button_is_one_consistent_constant():
    """خدمات مجازی must be a single shared constant, so renaming/recoloring it in the theme and
    listing it in the menu toggles all refer to the same button (it used to be a hardcoded string
    that the theme grouped under 'admin' and the menu snapshot could drift from)."""
    from app.services import menu_items, theme
    from app.texts import admin, common, virtual

    assert common.BTN_VIRTUAL == virtual.BTN_VIRTUAL == admin.BTN_VIRTUAL
    # it is in the main-menu on/off list
    labels = {key: label for key, label, _ in menu_items.ITEMS}
    assert labels["virtual"] == common.BTN_VIRTUAL
    # and in the theme (color/text), grouped with the other main-menu buttons, not under "admin"
    entries = [b for b in theme.known_buttons() if b.label == common.BTN_VIRTUAL]
    assert entries and all(b.group == "common" for b in entries)
