"""Tutorials admin (section='tutorials'): FSM add (title -> content), list, delete, tutorial channel.

Owner: feature E.

List in display order -> detail (preview, move up/down, enable/disable, delete with confirmation);
add form: title -> content (text, or photo/video/document/animation with caption; formatting kept with
`html_text`) -> confirmation; tutorial channel form (@username or https://t.me/… link; clear button).
"""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Category, Tutorial
from app.filters import IsAdmin
from app.handlers.user.tutorials import channel_link, normalize_channel, plain, show_tutorial
from app.keyboards import support as kb
from app.keyboards.common import AdminCB
from app.keyboards.support import AtuCB
from app.services import deeplink
from app.services.ai import knowledge
from app.services.settings import K
from app.states.support import AdminTutorialForm
from app.texts import common
from app.texts import support as texts
from app.ui import glass_buttons as gb
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdate
from app.utils.text import esc, fit

router = Router(name="admin.tutorials")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
TITLE_MAX = 64
PREVIEW_CHARS = 600
MEDIA_KINDS = ("photo", "video", "animation", "document")


async def ordered(session: AsyncSession) -> list[Tutorial]:
    return list(
        (await session.execute(select(Tutorial).order_by(Tutorial.sort_order, Tutorial.id))).scalars().all()
    )


async def list_screen(app: App, session: AsyncSession) -> tuple[str, object]:
    items = await ordered(session)
    display, url = channel_link(await app.settings.get(K.TUTORIAL_CHANNEL))
    channel = esc(display or url) if url else texts.ADMIN_CHANNEL_NONE
    text = texts.ADMIN_TUTORIALS.format(
        total=len(items),
        active=sum(1 for t in items if t.is_active),
        channel=channel,
        hint=texts.ADMIN_TUTORIALS_HINT if items else texts.ADMIN_TUTORIALS_EMPTY,
    )
    return text, kb.admin_tutorials(items)


async def show_list(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str = "") -> None:
    text, markup = await list_screen(app, session)
    await render(event, app, notice + text, markup)  # type: ignore[arg-type]


def _preview(tutorial: Tutorial) -> str:
    if not tutorial.text:
        return texts.ADMIN_TUTORIAL_NO_TEXT
    return plain(tutorial.text)[:PREVIEW_CHARS] + ("…" if len(tutorial.text) > PREVIEW_CHARS else "")


async def show_detail(call: CallbackQuery, app: App, session: AsyncSession, tutorial: Tutorial) -> None:
    items = await ordered(session)
    ids = [t.id for t in items]
    position = ids.index(tutorial.id) + 1 if tutorial.id in ids else 1
    cat = await session.get(Category, tutorial.category_id) if tutorial.category_id else None
    cat_line = texts.ADMIN_TUT_CAT_LINE.format(category=esc(f"{cat.icon or '📁'} {cat.title}")) if cat else ""
    text = texts.ADMIN_TUTORIAL_VIEW.format(
        title=esc(tutorial.title),
        status=texts.ADMIN_TUTORIAL_ACTIVE if tutorial.is_active else texts.ADMIN_TUTORIAL_INACTIVE,
        kind=texts.CONTENT_KINDS.get(tutorial.media_type or "text", tutorial.media_type or ""),
        position=position,
        total=len(items),
        created=jdate(tutorial.created_at, app.config.tz),
        preview=_preview(tutorial),
    ) + cat_line
    await render(call, app, text, kb.admin_tutorial_view(tutorial, position == 1, position == len(items)))


async def _get(call: CallbackQuery, session: AsyncSession, tutorial_id: int) -> Tutorial | None:
    tutorial = await session.get(Tutorial, tutorial_id, populate_existing=True)
    if tutorial is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
    return tutorial


# --------------------------------------------------------------------------------------------- list / detail


@router.callback_query(AdminCB.filter(F.section == "tutorials"))
@router.callback_query(kb.AtuCB.filter(F.action == "home"))
async def tutorials_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_list(call, app, session)


@router.callback_query(kb.AtuCB.filter(F.action == "view"))
async def tutorial_detail(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    tutorial = await _get(call, session, callback_data.id)
    if tutorial is None:
        await show_list(call, app, session)
        return
    await show_detail(call, app, session, tutorial)


@router.callback_query(kb.AtuCB.filter(F.action == "preview"))
async def tutorial_preview(call: CallbackQuery, callback_data: kb.AtuCB, bot: Bot, app: App, session: AsyncSession) -> None:
    tutorial = await _get(call, session, callback_data.id)
    if tutorial is None:
        return
    await show_tutorial(call, app, bot, tutorial, kb.admin_tutorial_preview_back(tutorial.id))


@router.callback_query(kb.AtuCB.filter(F.action.in_({"up", "down"})))
async def tutorial_move(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    items = await ordered(session)
    ids = [t.id for t in items]
    if callback_data.id not in ids:
        await call.answer(common.NOT_FOUND, show_alert=True)
        await show_list(call, app, session)
        return
    index = ids.index(callback_data.id)
    target = index - 1 if callback_data.action == "up" else index + 1
    if not 0 <= target < len(items):
        await call.answer(texts.ADMIN_TUTORIAL_EDGE)
        await show_detail(call, app, session, items[index])
        return
    items[index], items[target] = items[target], items[index]
    for order, item in enumerate(items):  # normalise the order (also fixes duplicates)
        item.sort_order = order
    await session.flush()
    await call.answer(texts.ADMIN_TUTORIAL_MOVED)
    await knowledge.invalidate(app)
    await show_detail(call, app, session, items[target])


@router.callback_query(kb.AtuCB.filter(F.action == "toggle"))
async def tutorial_toggle(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    tutorial = await _get(call, session, callback_data.id)
    if tutorial is None:
        await show_list(call, app, session)
        return
    tutorial.is_active = not tutorial.is_active
    await session.flush()
    await knowledge.invalidate(app)
    await show_detail(call, app, session, tutorial)


@router.callback_query(kb.AtuCB.filter(F.action == "del"))
async def tutorial_delete_ask(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    tutorial = await _get(call, session, callback_data.id)
    if tutorial is None:
        await show_list(call, app, session)
        return
    await render(
        call,
        app,
        texts.ADMIN_TUTORIAL_DELETE_CONFIRM.format(title=esc(tutorial.title)),
        kb.admin_tutorial_delete(tutorial.id),
    )


@router.callback_query(kb.AtuCB.filter(F.action == "del_ok"))
async def tutorial_delete(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    tutorial = await session.get(Tutorial, callback_data.id, populate_existing=True)
    if tutorial is None:  # double click / another admin
        await call.answer(common.NOT_FOUND)
        await show_list(call, app, session)
        return
    title = tutorial.title
    await session.delete(tutorial)
    await session.flush()
    await knowledge.invalidate(app)
    await show_list(call, app, session, texts.ADMIN_TUTORIAL_DELETED.format(title=esc(title)))


# --------------------------------------------------------------------------------------------- add form


def _cancel() -> object:
    return kb.form_cancel(kb.AtuCB(action="home"))


@router.callback_query(kb.AtuCB.filter(F.action == "add"))
async def tutorial_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminTutorialForm.title)
    await render(call, app, texts.ADMIN_TUTORIAL_TITLE_ASK.format(max=TITLE_MAX), _cancel())  # type: ignore[arg-type]


@router.message(AdminTutorialForm.title, NOT_COMMAND)
async def tutorial_title(message: Message, app: App, state: FSMContext) -> None:
    ask = texts.ADMIN_TUTORIAL_TITLE_ASK.format(max=TITLE_MAX)
    title = " ".join((message.text or "").split())
    if message.text is None:
        error = common.SEND_TEXT
    elif not title:
        error = texts.ADMIN_TUTORIAL_TITLE_EMPTY
    elif len(title) > TITLE_MAX:
        error = texts.ADMIN_TUTORIAL_TITLE_TOO_LONG.format(max=TITLE_MAX, length=len(title))
    else:
        error = ""
    if error:
        await render(message, app, error + "\n\n" + ask, _cancel())  # type: ignore[arg-type]
        return
    await state.update_data(title=title)
    await state.set_state(AdminTutorialForm.content)
    await render(message, app, texts.ADMIN_TUTORIAL_CONTENT_ASK.format(title=esc(title)), _cancel())  # type: ignore[arg-type]


def _content(message: Message) -> tuple[str | None, str | None, str] | None:
    """(media_type, file_id, html text) of the admin's message, or None if not accepted."""
    if message.text is not None:
        return None, None, message.html_text
    if message.photo:
        return "photo", message.photo[-1].file_id, message.html_text if message.caption else ""
    if message.video:
        return "video", message.video.file_id, message.html_text if message.caption else ""
    if message.animation:
        return "animation", message.animation.file_id, message.html_text if message.caption else ""
    if message.document:
        return "document", message.document.file_id, message.html_text if message.caption else ""
    return None


@router.message(AdminTutorialForm.content, NOT_COMMAND)
async def tutorial_content(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    title = data.get("title")
    if not title:
        await state.clear()
        await render(message, app, texts.ADMIN_TUTORIAL_FORM_EXPIRED, _cancel())  # type: ignore[arg-type]
        return
    ask = texts.ADMIN_TUTORIAL_CONTENT_ASK.format(title=esc(title))
    content = _content(message)
    if content is None:
        await render(message, app, texts.ADMIN_TUTORIAL_CONTENT_INVALID + "\n\n" + ask, _cancel())  # type: ignore[arg-type]
        return
    media_type, file_id, text = content
    if media_type is None and not (message.text or "").strip():
        await render(message, app, texts.ADMIN_TUTORIAL_CONTENT_EMPTY + "\n\n" + ask, _cancel())  # type: ignore[arg-type]
        return
    await state.update_data(
        media_type=media_type, file_id=file_id, text=text,
        tu_buttons=_tu_buttons(data), tu_length=len(message.text or message.caption or ""),
    )
    await _show_confirm(message, state, app)


# ---------------------------------------------------------------- inline-button builder


def _tu_buttons(data: dict) -> list[dict]:
    return list(data.get("tu_buttons") or [])


async def _show_confirm(event: Message | CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminTutorialForm.confirm)
    data = await state.get_data()
    nbtn = len(_tu_buttons(data))
    text = texts.ADMIN_TUTORIAL_CONFIRM.format(
        title=esc(data.get("title", "")),
        kind=texts.CONTENT_KINDS.get(data.get("media_type") or "text", ""),
        length=int(data.get("tu_length") or len(plain(data.get("text") or ""))),
    )
    if nbtn:
        text += texts.TUT_CONFIRM_BUTTONS.format(count=nbtn)
    await render(event, app, text, kb.admin_tutorial_confirm())


async def show_builder(event: Message | CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(None)
    data = await state.get_data()
    buttons = _tu_buttons(data)
    if buttons:
        lines = "\n".join(
            texts.TUT_BUTTON_LINE.format(
                i=i, color=gb.COLORS[gb.color_of(b)][0], label=esc(b["label"]), target=esc(gb.target_label(b))
            )
            for i, b in enumerate(buttons, 1)
        )
    else:
        lines = texts.TUT_NO_BUTTONS
    builder = Kb()
    for idx, b in enumerate(buttons):
        builder.row(
            blue(f"✏️ {fit(b['label'], 20)}", AtuCB(action="btn_one", id=idx)),
            red("🗑", AtuCB(action="btn_del", id=idx)),
        )
    if len(buttons) < gb.MAX_BUTTONS:
        builder.row(green(texts.TUT_BTN_ADD, AtuCB(action="btnadd")))
    if buttons:
        builder.row(red(texts.TUT_BTN_CLEAR, AtuCB(action="btnclear")))
    builder.row(green(texts.TUT_BTN_DONE, AtuCB(action="builder_done")))
    builder.back(AtuCB(action="builder_done"))
    await render(event, app, texts.TUT_BUILDER.format(buttons=lines), builder.markup())


@router.callback_query(AtuCB.filter(F.action == "builder"))
async def cb_builder(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await show_builder(call, app=app, state=state)


@router.callback_query(AtuCB.filter(F.action == "builder_done"))
async def cb_builder_done(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    edit_id = data.get("tu_edit_id")
    if edit_id:  # editing an existing tutorial's buttons
        tutorial = await session.get(Tutorial, int(edit_id))
        if tutorial is not None:
            tutorial.buttons = _tu_buttons(data)
            await session.flush()
            await knowledge.invalidate(app)
        await state.clear()
        if tutorial is not None:
            await show_detail(call, app, session, tutorial)
        else:
            await show_list(call, app, session)
        return
    await _show_confirm(call, state, app)


@router.callback_query(AtuCB.filter(F.action == "btnadd"))
async def cb_btn_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if len(_tu_buttons(await state.get_data())) >= gb.MAX_BUTTONS:
        await call.answer(texts.TUT_MAX_BUTTONS, show_alert=True)
        return
    await state.update_data(tu_edit_idx=None)
    await state.set_state(AdminTutorialForm.button_label)
    await render(call, app, texts.TUT_ASK_LABEL, Kb().back(AtuCB(action="builder")).markup())


@router.callback_query(AtuCB.filter(F.action == "btn_del"))
async def cb_btn_del_one(call: CallbackQuery, callback_data: AtuCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    buttons = _tu_buttons(data)
    idx = callback_data.id
    if 0 <= idx < len(buttons):
        removed = buttons.pop(idx)
        await state.update_data(tu_buttons=buttons, tu_edit_idx=None)
        await call.answer(f"🗑 کلید «{removed['label']}» حذف شد.")
    await show_builder(call, app=app, state=state)


@router.callback_query(AtuCB.filter(F.action == "btn_one"))
async def cb_btn_one(call: CallbackQuery, callback_data: AtuCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    buttons = _tu_buttons(data)
    idx = callback_data.id
    if not (0 <= idx < len(buttons)):
        await show_builder(call, app=app, state=state)
        return
    b = buttons[idx]
    await state.update_data(tu_edit_idx=idx)
    kb_one = (
        Kb()
        .row(
            blue("✏️ ویرایش متن", AtuCB(action="btn_e_lbl", id=idx)),
            blue("🎨 تغییر رنگ", AtuCB(action="btn_e_col", id=idx)),
        )
        .row(
            blue("🔗 تغییر مقصد", AtuCB(action="btn_e_tgt", id=idx)),
            red("🗑 حذف این کلید", AtuCB(action="btn_del", id=idx)),
        )
        .back(AtuCB(action="builder"))
        .markup()
    )
    await render(
        call,
        app,
        f"🔘 <b>مدیریت کلید شیشه‌ای:</b> {esc(b['label'])}\n• مقصد فعلی: <code>{esc(gb.target_label(b))}</code>",
        kb_one,
    )


@router.callback_query(AtuCB.filter(F.action == "btn_e_lbl"))
async def cb_btn_edit_label(call: CallbackQuery, callback_data: AtuCB, app: App, state: FSMContext) -> None:
    await state.update_data(tu_edit_idx=callback_data.id, tu_edit_field="label")
    await state.set_state(AdminTutorialForm.button_label)
    await render(call, app, texts.TUT_ASK_LABEL, Kb().back(AtuCB(action="btn_one", id=callback_data.id)).markup())


@router.callback_query(AtuCB.filter(F.action == "btn_e_col"))
async def cb_btn_edit_color(call: CallbackQuery, callback_data: AtuCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    buttons = _tu_buttons(data)
    idx = callback_data.id
    if not (0 <= idx < len(buttons)):
        await show_builder(call, app=app, state=state)
        return
    await state.update_data(tu_edit_idx=idx, tu_edit_field="color")
    picker = Kb().row(
        blue(texts.TUT_COLOR_BLUE, AtuCB(action="btncolor", arg="blue")),
        green(texts.TUT_COLOR_GREEN, AtuCB(action="btncolor", arg="green")),
        red(texts.TUT_COLOR_RED, AtuCB(action="btncolor", arg="red")),
    )
    picker.back(AtuCB(action="btn_one", id=idx))
    await render(call, app, texts.TUT_ASK_COLOR.format(label=esc(buttons[idx]["label"])), picker.markup())


@router.callback_query(AtuCB.filter(F.action == "btn_e_tgt"))
async def cb_btn_edit_target(call: CallbackQuery, callback_data: AtuCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    buttons = _tu_buttons(data)
    idx = callback_data.id
    if not (0 <= idx < len(buttons)):
        await show_builder(call, app=app, state=state)
        return
    await state.update_data(tu_edit_idx=idx, tu_edit_field="target")
    await _show_target(call, app, state, buttons[idx]["label"])


@router.message(AdminTutorialForm.button_label, F.text, NOT_COMMAND)
async def msg_btn_label(message: Message, app: App, state: FSMContext) -> None:
    label = (message.text or "").strip()
    if not label or len(label) > 64:
        await message.answer(texts.TUT_LABEL_BAD)
        return
    data = await state.get_data()
    edit_idx = data.get("tu_edit_idx")
    if edit_idx is not None and data.get("tu_edit_field") == "label":
        buttons = _tu_buttons(data)
        if 0 <= int(edit_idx) < len(buttons):
            buttons[int(edit_idx)]["label"] = label
            await state.update_data(tu_buttons=buttons, tu_edit_idx=None, tu_edit_field=None)
            await state.set_state(None)
            await show_builder(message, app=app, state=state)
            return
    await state.update_data(tu_label=label)
    await state.set_state(None)
    picker = Kb().row(
        blue(texts.TUT_COLOR_BLUE, AtuCB(action="btncolor", arg="blue")),
        green(texts.TUT_COLOR_GREEN, AtuCB(action="btncolor", arg="green")),
        red(texts.TUT_COLOR_RED, AtuCB(action="btncolor", arg="red")),
    )
    picker.back(AtuCB(action="builder"))
    await render(message, app, texts.TUT_ASK_COLOR.format(label=esc(label)), picker.markup())


async def _show_target(event: Message | CallbackQuery, app: App, state: FSMContext, label: str) -> None:
    await state.set_state(AdminTutorialForm.button_target)
    picker = Kb()
    for key, lbl in deeplink.TARGETS.items():
        picker.row(blue(lbl, AtuCB(action="btntarget", arg=key)))
    picker.row(green(texts.TUT_TARGET_CUSTOM, AtuCB(action="btntarget", arg="_url")))
    picker.back(AtuCB(action="builder"))
    await render(event, app, texts.TUT_ASK_TARGET.format(label=esc(label)), picker.markup())


@router.callback_query(AtuCB.filter(F.action == "btncolor"))
async def cb_btn_color(call: CallbackQuery, callback_data: AtuCB, app: App, state: FSMContext) -> None:
    color = callback_data.arg if callback_data.arg in gb.COLORS else gb.DEFAULT_COLOR
    data = await state.get_data()
    edit_idx = data.get("tu_edit_idx")
    if edit_idx is not None and data.get("tu_edit_field") == "color":
        buttons = _tu_buttons(data)
        if 0 <= int(edit_idx) < len(buttons):
            buttons[int(edit_idx)]["color"] = color
            await state.update_data(tu_buttons=buttons, tu_edit_idx=None, tu_edit_field=None)
            await call.answer("✅ رنگ کلید تغییر کرد.")
            await show_builder(call, app=app, state=state)
            return
    await state.update_data(tu_color=color)
    await _show_target(call, app, state, str(data.get("tu_label") or ""))


@router.callback_query(AtuCB.filter(F.action == "btntarget"))
async def cb_btn_target(call: CallbackQuery, callback_data: AtuCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    label = str(data.get("tu_label") or "")
    color = str(data.get("tu_color") or gb.DEFAULT_COLOR)
    if callback_data.arg == "_url":
        await state.set_state(AdminTutorialForm.button_url)
        await render(call, app, texts.TUT_ASK_URL, Kb().back(AtuCB(action="builder")).markup())
        return
    if not deeplink.is_target(callback_data.arg):
        await call.answer()
        return
    buttons = _tu_buttons(data)
    edit_idx = data.get("tu_edit_idx")
    if edit_idx is not None and 0 <= int(edit_idx) < len(buttons):
        buttons[int(edit_idx)]["target"] = callback_data.arg
        buttons[int(edit_idx)].pop("url", None)
        await state.update_data(tu_buttons=buttons, tu_edit_idx=None, tu_edit_field=None)
        await call.answer("✅ مقصد کلید بروزرسانی شد.")
        await show_builder(call, app=app, state=state)
        return
    buttons.append({"label": label, "target": callback_data.arg, "color": color})
    await state.update_data(tu_buttons=buttons, tu_label=None, tu_color=None)
    await call.answer(texts.TUT_BUTTON_ADDED.format(label=label))
    await show_builder(call, app=app, state=state)


@router.message(AdminTutorialForm.button_url, F.text, NOT_COMMAND)
async def msg_btn_url(message: Message, app: App, state: FSMContext) -> None:
    url = (message.text or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")) or " " in url or len(url) > 256:
        await message.answer(texts.TUT_BAD_URL)
        return
    data = await state.get_data()
    buttons = _tu_buttons(data)
    edit_idx = data.get("tu_edit_idx")
    if edit_idx is not None and 0 <= int(edit_idx) < len(buttons):
        buttons[int(edit_idx)]["url"] = url
        buttons[int(edit_idx)].pop("target", None)
        await state.update_data(tu_buttons=buttons, tu_edit_idx=None, tu_edit_field=None)
        await show_builder(message, app=app, state=state)
        return
    buttons.append({"label": str(data.get("tu_label") or ""), "url": url, "color": str(data.get("tu_color") or gb.DEFAULT_COLOR)})
    await state.update_data(tu_buttons=buttons, tu_label=None, tu_color=None)
    await show_builder(message, app=app, state=state)


@router.callback_query(AtuCB.filter(F.action == "btnclear"))
async def cb_btn_clear(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.update_data(tu_buttons=[])
    await call.answer(texts.TUT_BUTTONS_CLEARED)
    await show_builder(call, app=app, state=state)


@router.callback_query(AtuCB.filter(F.action == "btnedit"))
async def cb_btn_edit(call: CallbackQuery, callback_data: AtuCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    """Open the glass-button builder for an already-saved tutorial."""
    tutorial = await _get(call, session, callback_data.id)
    if tutorial is None:
        return
    await state.set_state(None)
    await state.set_data({"tu_edit_id": tutorial.id, "tu_buttons": list(tutorial.buttons or [])})
    await show_builder(call, app=app, state=state)


@router.message(AdminTutorialForm.confirm, NOT_COMMAND)
async def tutorial_confirm_typed(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    await render(
        message,
        app,
        common.UNKNOWN_INPUT
        + "\n\n"
        + texts.ADMIN_TUTORIAL_CONFIRM.format(
            title=esc(data.get("title", "")),
            kind=texts.CONTENT_KINDS.get(data.get("media_type") or "text", ""),
            length=len(plain(data.get("text") or "")),
        ),
        kb.admin_tutorial_confirm(),
    )


@router.callback_query(kb.AtuCB.filter(F.action == "save"))
async def tutorial_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    if await state.get_state() != AdminTutorialForm.confirm.state:
        await call.answer(texts.ADMIN_TUTORIAL_FORM_EXPIRED, show_alert=True)
        await show_list(call, app, session)
        return
    data = await state.get_data()
    await state.clear()  # cleared first: a double click cannot add the tutorial twice
    if not data.get("title"):
        await show_list(call, app, session)
        return
    max_order = (await session.execute(select(func.max(Tutorial.sort_order)))).scalar_one_or_none()
    tutorial = Tutorial(
        title=data["title"],
        text=data.get("text") or "",
        media_type=data.get("media_type"),
        file_id=data.get("file_id"),
        buttons=_tu_buttons(data),
        sort_order=(max_order if max_order is not None else -1) + 1,
        is_active=True,
    )
    session.add(tutorial)
    await session.flush()
    await knowledge.invalidate(app)
    await show_list(call, app, session, texts.ADMIN_TUTORIAL_SAVED.format(title=esc(tutorial.title)))


# --------------------------------------------------------------------------------------------- channel


async def _channel_ask(app: App) -> tuple[str, bool]:
    display, url = channel_link(await app.settings.get(K.TUTORIAL_CHANNEL))
    current = esc(display or url) if url else texts.ADMIN_CHANNEL_NONE
    return texts.ADMIN_CHANNEL_ASK.format(current=current), bool(url)


@router.callback_query(kb.AtuCB.filter(F.action == "channel"))
async def channel_start(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(AdminTutorialForm.channel)
    text, has_channel = await _channel_ask(app)
    await render(call, app, text, kb.admin_channel(has_channel))


@router.message(AdminTutorialForm.channel, NOT_COMMAND)
async def channel_save(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value = normalize_channel(message.text or "") if message.text else None
    if value is None:
        text, has_channel = await _channel_ask(app)
        await render(message, app, texts.ADMIN_CHANNEL_INVALID + "\n\n" + text, kb.admin_channel(has_channel))
        return
    await app.settings.set(K.TUTORIAL_CHANNEL, value)
    await knowledge.invalidate(app)
    await state.clear()
    await show_list(message, app, session, texts.ADMIN_CHANNEL_SAVED.format(channel=esc(value)))


@router.callback_query(kb.AtuCB.filter(F.action == "channel_clear"))
async def channel_clear(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await app.settings.set(K.TUTORIAL_CHANNEL, None)
    await knowledge.invalidate(app)
    await show_list(call, app, session, texts.ADMIN_CHANNEL_CLEARED)


# --------------------------------------------------------------------------------------------- categories


async def _tut_categories(session: AsyncSession) -> list[Category]:
    return list(
        (
            await session.execute(
                select(Category).where(Category.kind == "tutorial").order_by(Category.sort_order, Category.id)
            )
        ).scalars().all()
    )


async def _show_cats(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str = "") -> None:
    cats = await _tut_categories(session)
    text = texts.ADMIN_TUT_CATS.format(count=len(cats)) if cats else texts.ADMIN_TUT_CATS_EMPTY
    await render(event, app, notice + text, kb.admin_tut_cats(cats))


@router.callback_query(kb.AtuCB.filter(F.action == "cats"))
async def tut_cats(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_cats(call, app, session)


@router.callback_query(kb.AtuCB.filter(F.action == "cat_add"))
async def tut_cat_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminTutorialForm.cat_title)
    await render(call, app, texts.ADMIN_TUT_CAT_ASK_TITLE, kb.form_cancel(kb.AtuCB(action="cats")))


@router.message(AdminTutorialForm.cat_title, NOT_COMMAND)
async def tut_cat_title(message: Message, app: App, state: FSMContext) -> None:
    title = " ".join((message.text or "").split())
    if not title or len(title) > 64:
        await render(message, app, texts.ADMIN_TUTORIAL_TITLE_EMPTY + "\n\n" + texts.ADMIN_TUT_CAT_ASK_TITLE, kb.form_cancel(kb.AtuCB(action="cats")))
        return
    await state.update_data(cat_title=title)
    await state.set_state(AdminTutorialForm.cat_icon)
    await render(message, app, texts.ADMIN_TUT_CAT_ASK_ICON, kb.form_cancel(kb.AtuCB(action="cats")))


@router.message(AdminTutorialForm.cat_icon, NOT_COMMAND)
async def tut_cat_icon(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    icon = None if raw in ("-", "ـ", "") else raw[:16]
    data = await state.get_data()
    title = str(data.get("cat_title") or "")
    await state.clear()
    if not title:
        await _show_cats(message, app, session)
        return
    max_order = (await session.execute(select(func.max(Category.sort_order)).where(Category.kind == "tutorial"))).scalar_one_or_none()
    cat = Category(kind="tutorial", title=title, icon=icon, sort_order=(max_order if max_order is not None else -1) + 1, is_active=True)
    session.add(cat)
    await session.flush()
    await _show_cats(message, app, session, texts.ADMIN_TUT_CAT_SAVED.format(title=esc(title)))


@router.callback_query(kb.AtuCB.filter(F.action == "cat_view"))
async def tut_cat_view(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    cat = await session.get(Category, callback_data.id)
    if cat is None or cat.kind != "tutorial":
        await call.answer(common.NOT_FOUND, show_alert=True)
        await _show_cats(call, app, session)
        return
    text = texts.ADMIN_TUT_CAT_VIEW.format(
        icon=cat.icon or "📁",
        title=esc(cat.title),
        status=texts.ADMIN_TUTORIAL_ACTIVE if cat.is_active else texts.ADMIN_TUTORIAL_INACTIVE,
    )
    await render(call, app, text, kb.admin_tut_cat_view(cat))


@router.callback_query(kb.AtuCB.filter(F.action == "cat_tog"))
async def tut_cat_toggle(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    cat = await session.get(Category, callback_data.id)
    if cat is None or cat.kind != "tutorial":
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    cat.is_active = not cat.is_active
    await session.flush()
    await tut_cat_view(call, callback_data, app, session)


@router.callback_query(kb.AtuCB.filter(F.action == "cat_del"))
async def tut_cat_delete(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    cat = await session.get(Category, callback_data.id)
    if cat is None or cat.kind != "tutorial":
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    title = cat.title
    await session.delete(cat)
    await session.flush()
    await _show_cats(call, app, session, texts.ADMIN_TUT_CAT_DELETED.format(title=esc(title)))


@router.callback_query(kb.AtuCB.filter(F.action == "setcat"))
async def tut_set_cat(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    tutorial = await _get(call, session, callback_data.id)
    if tutorial is None:
        return
    cats = await _tut_categories(session)
    await render(
        call,
        app,
        texts.ADMIN_TUT_PICK_CAT.format(title=esc(tutorial.title)),
        kb.admin_tut_pick_cat(cats, action="setcatok", target_id=tutorial.id, back_cb=kb.AtuCB(action="view", id=tutorial.id)),
    )


@router.callback_query(kb.AtuCB.filter(F.action == "setcatok"))
async def tut_set_cat_ok(call: CallbackQuery, callback_data: kb.AtuCB, app: App, session: AsyncSession) -> None:
    tutorial = await _get(call, session, callback_data.id)
    if tutorial is None:
        return
    cat_id = int(callback_data.arg or 0) or None
    if cat_id is not None:
        cat = await session.get(Category, cat_id)
        if cat is None or cat.kind != "tutorial":
            cat_id = None
    tutorial.category_id = cat_id
    await session.flush()
    await show_detail(call, app, session, tutorial)


__all__ = ["router"]
