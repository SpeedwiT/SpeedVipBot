"""Smart troubleshooting: health checks and fixes, error journal, per-user diagnosis and trace."""

from __future__ import annotations

from aiogram.methods import SendMessage

from app.keyboards.common import AdminCB
from app.keyboards.diagnostics import DiagCB
from app.services import diagnostics as diag
from app.services.settings import K
from app.texts import common
from app.texts import diagnostics as t


async def test_check_finds_and_fixes_problems(admin, app, bot):
    await app.settings.set(K.TOPUP_MIN, 20_000_000)  # above the maximum: no top-up could ever work
    await app.settings.set(K.CARD_ENABLED, True)  # on, but no card exists
    await app.emoji.upsert("💳", "123")
    report = await diag.run_checks(app, bot)
    by_key = {c.key: c for c in report.checks}
    assert by_key["settings"].status == diag.FAIL and by_key["settings"].fix == "settings"
    assert by_key["payments"].status == diag.FAIL and by_key["payments"].fix == "payments"
    assert by_key["db"].status == diag.OK and by_key["redis"].status == diag.OK and by_key["telegram"].status == diag.OK

    await admin.send("/start")
    await admin.click_data(AdminCB(section="diag"))
    assert "عیب‌یابی هوشمند" in admin.screen().text
    await admin.click(t.BTN_RUN)
    screen = admin.screen()
    assert "تنظیمات" in screen.text and "روش‌های پرداخت" in screen.text
    await admin.click(t.BTN_FIX.format(title=t.CHECK_SETTINGS)[:20])
    assert "پیش‌فرض" in admin.screen().text
    assert await app.settings.get(K.TOPUP_MIN) == 50_000
    ok, message = await diag.apply_fix(app, bot, "payments")
    assert ok and await app.settings.get(K.CARD_ENABLED) is False and "کارت" in message


async def test_unknown_premium_emoji_is_found_and_removed(app, bot, mock_session):
    await app.emoji.upsert("💳", "111")
    await app.emoji.upsert("🌍", "999")
    mock_session.unknown_emoji_ids = {"999"}
    check = await diag.check_emojis(app, bot)
    assert check.status == diag.FAIL and "🌍" in check.detail
    ok, _ = await diag.apply_fix(app, bot, "emojis")
    assert ok and [r.emoji for r in await app.emoji.list()] == ["💳"]


async def test_errors_are_journaled_and_alerted_once(tg, admin, app, monkeypatch, mock_session):
    from app.handlers.user import wallet

    async def boom(*args, **kwargs):
        raise RuntimeError("relation card_verifications does not exist")

    monkeypatch.setattr(wallet, "show_wallet", boom)
    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(common.BTN_WALLET)
    (first, second) = (await diag.recent_errors(app))[:2]
    assert first["type"] == "RuntimeError" and first["user"] == tg.user_id and first["sig"] == second["sig"]
    assert first["hint"] == t.HINT_MIGRATION
    alerts = [r for r in mock_session.requests if isinstance(r, SendMessage) and r.chat_id == 1000 and "خطای سیستم" in r.text]
    assert len(alerts) == 1  # the same error is reported once an hour
    await admin.send("/start")
    await admin.click_data(DiagCB(action="errors"))
    assert "RuntimeError" in admin.screen().text and "مایگریشن" in admin.screen().text


async def test_user_diagnosis_reset_and_trace(tg, admin, app, bot):
    from app.texts import wallet as wt

    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click(wt.BTN_TOPUP)
    await tg.click(wt.BTN_METHOD_CARD) if wt.BTN_METHOD_CARD in tg.screen().labels() else None
    await admin.send("/start")
    await admin.click_data(DiagCB(action="user"))
    await admin.send(str(tg.user_id))
    assert "عیب‌یابی کاربر" in admin.screen().text
    await admin.click(t.BTN_TRACE_ON)
    assert await diag.is_traced(app, tg.user_id)

    await tg.send("/start")
    await tg.click(common.BTN_WALLET)
    await tg.click_data("nope:unknown")  # a button nothing handles
    await admin.click(t.BTN_TRACE_SHOW)
    trace = admin.screen().text
    assert "user.wallet" in trace and "user.start" in trace and t.TRACE_FALLBACK in trace

    await diag.reset_user_state(app, bot, tg.user_id)
    assert (await diag.user_state(app, bot, tg.user_id))[0] is None


async def test_only_super_admins(admin, app, session):
    from app.db.models import Admin

    session.add(Admin(user_id=4321))
    await session.commit()
    app.invalidate_admins()
    panel_admin = admin.as_user(4321)
    await panel_admin.click_data(AdminCB(section="diag"))
    assert t.NOT_ALLOWED in panel_admin.alerts()
