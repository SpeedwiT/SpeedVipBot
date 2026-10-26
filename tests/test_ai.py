"""Feature E: AI support over a fake OpenRouter server, knowledge base, Markdown conversion, admin AI."""

from __future__ import annotations

import json
from typing import Any

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendChatAction, SendDocument, SendMessage
from aiohttp import web
from aiohttp.test_utils import TestServer
from pydantic import SecretStr
from sqlalchemy import func, select

from app.db.enums import ProductKind, Sender
from app.db.models import AiChat, AiMessage, DomainTld, Ticket, TicketMessage, User
from app.keyboards.common import AdminCB
from app.keyboards.support import QCB
from app.services.ai import client as client_module
from app.services.ai import knowledge
from app.services.ai.client import AIHTTPError, OpenRouterClient, parse_response
from app.services.settings import K
from app.texts import common
from app.texts import support as texts
from app.utils.markdown import md_to_html, split_text, strip_markdown
from tests.factories import make_category, make_product

ADMIN = 1000


def answer(content: str, *, model: str = "test/model", usage: dict | None = None) -> dict[str, Any]:
    return {
        "id": "gen-1",
        "model": model,
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        "usage": usage or {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


def tool_call(arguments: dict[str, Any] | str, call_id: str = "call_1") -> dict[str, Any]:
    args = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    return {
        "id": "gen-2",
        "model": "test/model",
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": call_id, "type": "function", "function": {"name": "create_ticket", "arguments": args}}],
                },
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
    }


class FakeOpenRouter:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: list[tuple[int, Any]] = []

    def queue(self, payload: Any, status: int = 200) -> None:
        self.responses.append((status, payload))

    async def handle(self, request: web.Request) -> web.Response:
        self.requests.append({"headers": dict(request.headers), "body": await request.json()})
        status, payload = self.responses.pop(0) if self.responses else (200, answer("پاسخ پیش‌فرض"))
        return web.json_response(payload, status=status)

    @property
    def last_body(self) -> dict[str, Any]:
        return self.requests[-1]["body"]


@pytest.fixture
async def openrouter(app, monkeypatch):
    fake = FakeOpenRouter()
    web_app = web.Application()
    web_app.router.add_post("/api/v1/chat/completions", fake.handle)

    async def models(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") == "Bearer sk-bad":
            return web.json_response({"error": {"message": "No auth credentials found"}}, status=401)
        return web.json_response({"data": []})

    web_app.router.add_get("/api/v1/models", models)
    server = TestServer(web_app)
    await server.start_server()
    monkeypatch.setattr(app.config, "openrouter_api_key", SecretStr("sk-test"))
    monkeypatch.setattr(app.config, "ai_base_url", str(server.make_url("/api/v1")))
    monkeypatch.setattr(client_module, "BACKOFF", 0)
    yield fake
    await server.close()


async def start_chat(tg) -> None:
    await tg.send("/start")
    await tg.click(common.BTN_SUPPORT)
    await tg.click(texts.BTN_AI)
    await tg.click(texts.BTN_AI_NEW)


async def user_row(session, user_id: int) -> User:
    user = await session.get(User, user_id, populate_existing=True)
    assert user is not None
    return user


# ------------------------------------------------------------------------------------------- availability


async def test_ai_disabled_without_key(tg):
    await tg.send("/start")
    await tg.click(common.BTN_SUPPORT)
    await tg.click(texts.BTN_AI)
    assert texts.AI_DISABLED in tg.screen().text
    assert texts.BTN_TICKETS in tg.screen().labels()
    await tg.click(texts.BTN_TICKETS)
    assert texts.TICKETS_MENU in tg.screen().text


async def test_ai_disabled_by_admin_switch(tg, app, openrouter):
    await app.settings.set(K.AI_ENABLED, False)
    await tg.send("/start")
    await tg.click(common.BTN_SUPPORT)
    await tg.click(texts.BTN_AI)
    assert texts.AI_DISABLED in tg.screen().text
    await tg.click_data(QCB(action="new"))
    assert texts.AI_DISABLED in tg.screen().text
    assert not openrouter.requests


# ------------------------------------------------------------------------------------------- chat


async def test_ai_chat_answer(tg, app, session, openrouter):
    category = await make_category(session, ProductKind.VPN, title="ویژه تانل")
    await make_product(session, ProductKind.VPN, title="پلن طلایی", price=80_000, data_gb=20, days=30, category_id=category.id)
    openrouter.queue(answer("**سلام!** قیمت پلن طلایی `80,000 تومان` است.\n\n- مورد اول\n- <script>"))
    await tg.send("/start")
    await tg.click(common.BTN_SUPPORT)
    await tg.click(texts.BTN_AI)
    home = tg.screen().text
    assert "پشتیبانی هوشمند" in home and "30" in home
    assert {texts.BTN_AI_NEW, texts.BTN_AI_HISTORY} <= set(tg.screen().labels())
    await tg.click(texts.BTN_AI_NEW)
    assert (await session.execute(select(func.count()).select_from(AiChat))).scalar_one() == 1
    prompt = tg.screen()
    assert "سؤالت رو بنویس" in prompt.text and texts.BTN_AI_END in prompt.labels()

    await tg.send("قیمت پلن طلایی چنده؟")
    reply = tg.screen()
    assert reply.message_id != prompt.message_id  # answers are new messages, not screens
    assert "<b>سلام!</b>" in reply.text and "<code>80,000 تومان</code>" in reply.text
    assert "• مورد اول" in reply.text and "&lt;script&gt;" in reply.text
    assert texts.BTN_AI_HUMAN in reply.labels() and texts.BTN_AI_END in reply.labels()
    assert prompt.markup is None  # buttons moved to the newest answer
    assert tg.sent(SendChatAction)

    request = openrouter.requests[-1]
    assert request["headers"]["Authorization"] == "Bearer sk-test"
    assert request["headers"]["HTTP-Referer"] == "https://t.me/SpeedVipBot"
    assert request["headers"]["X-Title"] == "SpeedVipBot"
    body = request["body"]
    assert body["model"] == app.config.ai_model and body["max_tokens"] == 1200 and body["tool_choice"] == "auto"
    assert body["tools"][0]["function"]["name"] == "create_ticket"
    system = body["messages"][0]["content"]
    assert body["messages"][0]["role"] == "system"
    assert "پلن طلایی" in system and "80,000 تومان" in system and "ویژه تانل" in system
    assert body["messages"][-1] == {"role": "user", "content": "قیمت پلن طلایی چنده؟"}

    chat = (await session.execute(select(AiChat))).scalar_one()
    assert chat.title == "قیمت پلن طلایی چنده؟" and chat.user_id == tg.user_id
    rows = (await session.execute(select(AiMessage).order_by(AiMessage.id))).scalars().all()
    assert [r.role for r in rows] == ["user", "assistant"]
    assert (await user_row(session, tg.user_id)).ai_count == 1

    # second question: the history is sent
    openrouter.queue(answer("بله"))
    await tg.send("ممنون")
    messages = openrouter.last_body["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert reply.markup is None


async def test_ai_text_only_and_commands_escape(tg, openrouter):
    await start_chat(tg)
    await tg.send_photo()
    assert texts.AI_TEXT_ONLY in tg.texts()[-1]
    await tg.send("/start")
    assert common.BTN_WALLET in tg.screen().labels()
    assert not openrouter.requests


async def test_ai_tool_call_creates_ticket(tg, app, session, openrouter):
    openrouter.queue(answer("لطفاً شماره سفارش را بفرستید."))
    openrouter.queue(tool_call({"subject": "پرداخت ثبت نشده", "priority": "urgent", "summary": "کاربر پرداخت کرده اما شارژ نشده"}))
    openrouter.queue(answer("تیکت **#1** برای شما ثبت شد و کارشناسان پاسخ می‌دهند."))
    await start_chat(tg)
    await tg.send("پول دادم ولی کیف پولم شارژ نشد")
    await tg.send("سفارش TXN-1234567890")
    ticket = (await session.execute(select(Ticket))).scalar_one()
    assert ticket.user_id == tg.user_id and ticket.subject == "پرداخت ثبت نشده" and ticket.priority == "urgent"
    msg = (await session.execute(select(TicketMessage))).scalar_one()
    assert msg.sender == Sender.AI.value
    assert "کاربر پرداخت کرده اما شارژ نشده" in msg.text and "کیف پولم شارژ نشد" in msg.text  # summary + transcript
    chat = (await session.execute(select(AiChat))).scalar_one()
    assert chat.ticket_id == ticket.id
    assert any("تیکت جدید از پشتیبان هوشمند — #1" in t for t in tg.texts(ADMIN))
    assert "<b>#1</b>" in tg.texts()[-1]
    # tool protocol: assistant message with tool_calls, then the tool result
    messages = openrouter.last_body["messages"]
    assert messages[-2]["role"] == "assistant" and messages[-2]["tool_calls"][0]["id"] == "call_1"
    assert messages[-1]["role"] == "tool" and messages[-1]["tool_call_id"] == "call_1"
    assert json.loads(messages[-1]["content"])["ticket_number"] == ticket.id
    # the escalate button now reports the existing ticket
    await tg.click(texts.BTN_AI_HUMAN)
    assert "قبلاً در تیکت #1" in tg.screen().text
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 1


async def test_ai_tool_call_respects_ticket_limit(tg, session, openrouter):
    from app.services import tickets as svc
    from tests.factories import make_user

    await make_user(session, tg.user_id)
    for i in range(3):
        await svc.create_ticket(session, user_id=tg.user_id, subject=f"t{i}", priority="low", content=svc.content_from_text("x"))
    await session.commit()
    openrouter.queue(tool_call({"subject": "x", "priority": "low", "summary": "y"}))
    openrouter.queue(answer("شما ۳ تیکت باز دارید."))
    await start_chat(tg)
    await tg.send("با پشتیبان صحبت کنم")
    result = json.loads(openrouter.last_body["messages"][-1]["content"])
    assert result["ok"] is False and result["error"] == "open_ticket_limit"
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 3


async def test_ai_tool_loop_is_bounded(tg, session, openrouter):
    for i in range(3):
        openrouter.queue(tool_call("not json", call_id=f"c{i}"))
    openrouter.queue(answer("پاسخ نهایی"))
    await start_chat(tg)
    await tg.send("سلام")
    assert len(openrouter.requests) == 4
    assert openrouter.last_body["tool_choice"] == "none"
    assert "پاسخ نهایی" in tg.texts()[-1]
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 0


async def test_ai_escalate_button(tg, session, openrouter):
    openrouter.queue(answer("لطفاً ساعت گوشی را تنظیم کنید."))
    await start_chat(tg)
    await tg.click_data(QCB(action="esc", id=1))
    assert texts.AI_ESCALATE_EMPTY in tg.alerts()
    await tg.send("وصل نمیشم")
    answer_msg = tg.screen()
    await tg.click(texts.BTN_AI_HUMAN)
    ticket = (await session.execute(select(Ticket))).scalar_one()
    assert ticket.subject.startswith("پشتیبان هوشمند: وصل نمیشم")
    assert "گفتگو به پشتیبان انسانی ارجاع شد" in tg.screen().text and "#1" in tg.screen().text
    assert not answer_msg.deleted and "ساعت گوشی" in answer_msg.text  # the conversation stays visible
    assert answer_msg.markup is None
    body = (await session.execute(select(TicketMessage))).scalar_one().text
    assert "وصل نمیشم" in body and "ساعت گوشی" in body
    assert any("تیکت جدید از پشتیبان هوشمند" in t for t in tg.texts(ADMIN))
    # the chat ended: typing now is not an AI question
    await tg.send("سلام")
    assert len(openrouter.requests) == 1


async def test_ai_escalate_ownership(tg, session, openrouter):
    await start_chat(tg)
    await tg.send("سلام")
    other = tg.as_user(5002)
    await other.send("/start")
    await other.click_data(QCB(action="esc", id=1))
    await other.click_data(QCB(action="view", id=1))
    await other.click_data(QCB(action="resume", id=1))
    assert other.alerts().count(texts.AI_CHAT_NOT_FOUND) == 3
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 0


async def test_ai_daily_limit(tg, admin, app, session, openrouter):
    await app.settings.set(K.AI_DAILY_LIMIT, 1)
    await start_chat(tg)
    await tg.send("سؤال اول")
    await tg.send("سؤال دوم")
    assert "سهمیه‌ی امروز تمام شد" in tg.texts()[-1]
    assert len(openrouter.requests) == 1
    assert (await user_row(session, tg.user_id)).ai_count == 1
    await tg.click_data(QCB(action="home"))
    assert "<b>0</b> از 1" in tg.screen().text
    # admins are unlimited
    await start_chat(admin)
    for i in range(3):
        await admin.send(f"سؤال مدیر {i}")
    assert len(openrouter.requests) == 4


async def test_ai_api_error_refunds_quota(tg, session, openrouter):
    for _ in range(3):
        openrouter.queue({"error": {"message": "upstream down"}}, status=502)
    await start_chat(tg)
    await tg.send("سلام")
    assert len(openrouter.requests) == 3  # 1 try + 2 retries
    assert "پاسخگو نیست" in tg.texts()[-1]
    assert texts.BTN_AI_HUMAN in tg.screen().labels()
    assert (await user_row(session, tg.user_id)).ai_count == 0
    # a 400 is not retried
    openrouter.queue({"error": {"message": "bad model"}}, status=400)
    await tg.send("دوباره")
    assert len(openrouter.requests) == 4
    assert (await user_row(session, tg.user_id)).ai_count == 0
    # the user can still escalate the failed conversation
    await tg.click(texts.BTN_AI_HUMAN)
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 1


async def test_ai_answer_falls_back_to_plain_text(tg, mock_session, openrouter):
    openrouter.queue(answer("**bold** text"))
    await start_chat(tg)
    mock_session.fail_with[SendMessage] = TelegramBadRequest(
        method=SendMessage(chat_id=1, text="x"), message="Bad Request: can't parse entities"
    )
    await tg.send("سلام")
    sent = tg.sent(SendMessage)[-1]
    assert sent.parse_mode is None and sent.text == "bold text"
    assert texts.BTN_AI_HUMAN in tg.screen().labels()


async def test_ai_long_answer_is_split(tg, openrouter):
    openrouter.queue(answer("\n".join(f"خط شماره {i} " + "متن " * 30 for i in range(60))))
    await start_chat(tg)
    await tg.send("یک توضیح طولانی بده")
    messages = [m for m in tg.session.chat_messages(tg.user_id) if "خط شماره" in (m.text or "")]
    assert len(messages) >= 2
    assert all(len(m.text) <= 4096 for m in messages)
    assert messages[-1].markup is not None and messages[0].markup is None


async def test_ai_end_and_previous_chats(tg, session, openrouter):
    openrouter.queue(answer("پاسخ اول"))
    await start_chat(tg)
    await tg.send("سؤال درباره دامنه")
    answer_msg = tg.screen()
    await tg.click(texts.BTN_AI_END)
    assert not answer_msg.deleted and answer_msg.markup is None
    assert texts.BTN_AI_NEW in tg.screen().labels()
    await tg.send("پیام بعد از پایان")  # not sent to the AI anymore
    assert len(openrouter.requests) == 1

    await tg.send("/start")
    await tg.click(common.BTN_SUPPORT)
    await tg.click(texts.BTN_AI)
    await tg.click(texts.BTN_AI_HISTORY)
    assert texts.AI_CHATS in tg.screen().text
    await tg.click("سؤال درباره دامنه")
    view = tg.screen().text
    assert "سؤال درباره دامنه" in view and "پاسخ اول" in view
    await tg.click(texts.BTN_AI_CONTINUE)
    assert "ادامه‌ی گفتگو" in tg.screen().text
    openrouter.queue(answer("پاسخ دوم"))
    await tg.send("سؤال دوم")
    roles = [m["role"] for m in openrouter.last_body["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    assert (await session.execute(select(func.count()).select_from(AiChat))).scalar_one() == 1


async def test_ai_new_chat_reuses_empty_chat(tg, session, openrouter):
    await start_chat(tg)
    await tg.click(texts.BTN_AI_END)
    await tg.click(texts.BTN_AI_NEW)
    assert (await session.execute(select(func.count()).select_from(AiChat))).scalar_one() == 1
    await tg.click(texts.BTN_AI_END)
    await tg.click(texts.BTN_AI_HISTORY)
    assert texts.AI_CHATS_EMPTY in tg.screen().text  # empty chats are not listed


# ------------------------------------------------------------------------------------------- knowledge


async def test_knowledge_is_live(app, session):
    vps = await make_category(session, ProductKind.VPS, title="سرور آلمان")
    await make_product(session, ProductKind.VPS, title="VPS-2", price=450_000, days=30, category_id=vps.id, specs={"cpu": "2 vCPU", "ram": "4 GB"})
    await make_product(session, ProductKind.VPN, title="ناموجود", price=10_000, stock=0)
    await make_product(session, ProductKind.VPN, title="مخفی", price=10_000, is_active=False)
    session.add(DomainTld(tld="com", register_price=900_000, renew_price=950_000))
    await session.commit()
    await app.settings.set(K.AI_EXTRA_PROMPT, "ساعات کاری: 9 تا 21")
    await app.settings.set(K.SUPPORT_USERNAME, "@speed_support")
    text = await knowledge.build_knowledge(app, fresh=True)
    assert "VPS-2" in text and "450,000 تومان" in text and "پردازنده: 2 vCPU" in text and "سرور آلمان" in text
    assert "ناموجود" in text and "مخفی" not in text
    assert ".com" in text and "900,000 تومان" in text
    assert "ساعات کاری: 9 تا 21" in text and "@speed_support" in text
    assert "3,000 تومان" in text  # custom plan price per GB
    assert "10٪" in text  # referral
    assert "v2rayNG" in text and "ssh root@IP" in text
    # cached for a minute; fresh=True or invalidate() rebuilds
    await app.settings.set(K.AI_EXTRA_PROMPT, "متن جدید")
    assert "ساعات کاری" in await knowledge.build_knowledge(app)
    await knowledge.invalidate(app)
    assert "متن جدید" in await knowledge.build_knowledge(app)


# ------------------------------------------------------------------------------------------- client


def test_parse_response_variants():
    result = parse_response(
        {
            "model": "m",
            "choices": [
                {
                    "message": {
                        "content": [{"type": "text", "text": "سلام"}],
                        "tool_calls": [{"id": "a", "function": {"name": "create_ticket", "arguments": {"subject": "s"}}}],
                    }
                }
            ],
        }
    )
    assert result.content == "سلام"
    assert result.tool_calls[0].parsed() == {"subject": "s"}
    with pytest.raises(AIHTTPError):
        parse_response({"error": {"message": "quota", "code": 402}})


async def test_client_retries_429_then_succeeds(app, openrouter):
    openrouter.queue({"error": {"message": "rate limited"}}, status=429)
    openrouter.queue(answer("ok"))
    client = OpenRouterClient.from_app(app, bot_username="SpeedVipBot")
    result = await client.complete([{"role": "user", "content": "hi"}])
    assert result.content == "ok" and len(openrouter.requests) == 2
    assert "tools" not in openrouter.last_body


# ------------------------------------------------------------------------------------------- markdown


def test_markdown_to_html():
    html = md_to_html("## عنوان\n**پررنگ** و *کج* و ~~خط~~\n`a<b`\n[لینک](https://t.me/x?a=1&b=2)\n- آیتم\n> نقل قول")
    assert "<b>عنوان</b>" in html and "<b>پررنگ</b>" in html and "<i>کج</i>" in html and "<s>خط</s>" in html
    assert "<code>a&lt;b</code>" in html
    assert '<a href="https://t.me/x?a=1&amp;b=2">لینک</a>' in html
    assert "• آیتم" in html and "<blockquote>نقل قول</blockquote>" in html
    assert md_to_html("<script>alert(1)</script> & co") == "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co"
    assert md_to_html("**unbalanced") == "**unbalanced"
    assert md_to_html("```bash\nls <dir>\n```") == '<pre><code class="language-bash">ls &lt;dir&gt;</code></pre>'
    assert md_to_html("@speed_teach_bot") == "@speed_teach_bot"  # underscores are not italics
    assert md_to_html("| a | b |\n|---|---|\n| 1 | 2 |") == "a • b\n1 • 2"
    assert md_to_html("[x](javascript:alert(1))") == "[x](javascript:alert(1))"


def test_strip_markdown_and_split():
    assert strip_markdown("**a** `b` [c](https://x.y)") == "a b c (https://x.y)"
    text = "```\n" + "\n".join("line %d" % i for i in range(400)) + "\n```"
    chunks = split_text(text, 1000)
    assert len(chunks) > 1 and all(len(c) <= 1000 for c in chunks)
    assert all(c.count("```") % 2 == 0 for c in chunks)
    assert split_text("") == []


# ------------------------------------------------------------------------------------------- admin


async def test_admin_ai_home_toggle_and_limit(admin, app, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="ai"))
    screen = admin.screen()
    assert "تنظیم نشده" in screen.text and app.config.ai_model in screen.text
    assert texts.BTN_AI_DISABLE in screen.labels()
    assert {b.text: b.style for b in screen.buttons()}[texts.BTN_AI_DISABLE] == "danger"
    await admin.click(texts.BTN_AI_DISABLE)
    assert await app.settings.get(K.AI_ENABLED) is False
    assert {b.text: b.style for b in admin.screen().buttons()}[texts.BTN_AI_ENABLE] == "primary"
    await admin.click(texts.BTN_AI_ENABLE)
    assert await app.settings.get(K.AI_ENABLED) is True

    await admin.click(texts.BTN_AI_LIMIT)
    await admin.send("abc")
    assert "عدد بین 0 تا 1,000" in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("5000")
    assert "عدد بین 0 تا 1,000" in admin.screen().text
    await admin.send("۱۵")
    assert await app.settings.get(K.AI_DAILY_LIMIT) == 15
    assert "سقف روزانه روی 15 پیام تنظیم شد" in admin.screen().text


async def test_admin_ai_extra_knowledge(admin, app):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="ai"))
    await admin.click(texts.BTN_AI_EXTRA)
    assert texts.ADMIN_AI_EXTRA_NONE in admin.screen().text
    await admin.send("x" * 4001)
    assert "حداکثر می‌تواند 4,000" in admin.screen().text
    await admin.send("بازگشت وجه فقط تا 24 ساعت <مهم>")
    assert await app.settings.get(K.AI_EXTRA_PROMPT) == "بازگشت وجه فقط تا 24 ساعت <مهم>"
    assert "بازگشت وجه" in await knowledge.build_knowledge(app)
    await admin.click(texts.BTN_AI_EXTRA)
    assert "&lt;مهم&gt;" in admin.screen().text
    await admin.click(texts.BTN_AI_EXTRA_CLEAR)
    assert await app.settings.get(K.AI_EXTRA_PROMPT) == ""


async def test_admin_ai_test_and_preview(admin, app, session, openrouter):
    openrouter.queue(tool_call({"subject": "تست", "priority": "high", "summary": "s"}))
    openrouter.queue(answer("پاسخ **تست**", model="openai/gpt-x", usage={"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050}))
    await admin.send("/start")
    await admin.click_data(AdminCB(section="ai"))
    assert "✅ تنظیم شده" in admin.screen().text
    await admin.click(texts.BTN_AI_TEST)
    await admin.send("یک سؤال تستی")
    texts_now = admin.texts()
    assert any("پاسخ <b>تست</b>" in t for t in texts_now)
    usage = texts_now[-1]
    assert "openai/gpt-x" in usage and "1,050" in usage and "1,050" in usage and "بالا" in usage
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 0
    assert json.loads(openrouter.last_body["messages"][-1]["content"])["ticket_number"] == 0
    await admin.click(texts.BTN_AI_TEST_END)
    assert texts.BTN_AI_TEST in admin.screen().labels()

    await admin.click(texts.BTN_AI_KB)
    assert "پیش‌نمایش دانش‌نامه" in admin.screen().text and "<pre>" in admin.screen().text
    assert len(admin.screen().text) < 4096
    await admin.click(texts.BTN_AI_KB_FILE)
    assert admin.sent(SendDocument)


async def test_admin_ai_test_error_and_no_key(admin, app, monkeypatch, openrouter):
    for _ in range(3):
        openrouter.queue({"error": {"message": "server <down>"}}, status=503)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="ai"))
    await admin.click(texts.BTN_AI_TEST)
    await admin.send("سلام")
    assert "خطا در ارتباط با OpenRouter" in admin.texts()[-1] and "&lt;down&gt;" in admin.texts()[-1]
    monkeypatch.setattr(app.config, "openrouter_api_key", None)
    await admin.click(texts.BTN_AI_TEST_END)
    await admin.click(texts.BTN_AI_TEST)
    assert "کلید API تنظیم نشده" in admin.screen().text


async def test_regular_user_cannot_open_admin_ai(tg, app):
    await tg.send("/start")
    await tg.click_data(AdminCB(section="ai"))
    assert "هوش مصنوعی" not in (tg.screen().text or "")


async def test_admin_sets_ai_key_model_and_address_in_the_bot(admin, app, monkeypatch, openrouter):
    """No terminal needed: the key, the model and the API address are set in the AI section."""
    from aiogram.methods import DeleteMessage

    from app.services.ai.client import ai_settings
    from app.services.settings import K

    monkeypatch.setattr(app.config, "openrouter_api_key", None)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="ai"))
    assert "تنظیم نشده" in admin.screen().text
    await admin.click(texts.BTN_AI_KEY)
    await admin.send("sk-bad")
    assert "این کلید را نپذیرفت" in admin.screen().text
    assert await app.settings.get(K.AI_API_KEY) == ""
    await admin.send("sk-or-good-123456")
    assert "کلید API ذخیره شد و کار می‌کند" in admin.screen().text and "3456" in admin.screen().text
    assert admin.sent(DeleteMessage)  # the key never stays in the chat
    assert (await ai_settings(app)).api_key == "sk-or-good-123456"
    await admin.click(texts.BTN_AI_MODEL)
    await admin.send("openai/gpt-4o-mini")
    assert "openai/gpt-4o-mini" in admin.screen().text
    await admin.click(texts.BTN_AI_TEST)
    await admin.send("سلام")
    assert openrouter.last_body["model"] == "openai/gpt-4o-mini"
    assert openrouter.requests[-1]["headers"]["Authorization"] == "Bearer sk-or-good-123456"
    await admin.click(texts.BTN_AI_TEST_END)
    await admin.click(texts.BTN_AI_BASE_URL)
    await admin.send("http://insecure.example")
    assert texts.ADMIN_AI_BASE_URL_INVALID in admin.screen().text
    await admin.send("https://api.example.com/v1/")
    assert (await ai_settings(app)).base_url == "https://api.example.com/v1"
    await admin.click(texts.BTN_AI_BASE_URL)
    await admin.click(texts.BTN_AI_SETTING_RESET)
    assert (await ai_settings(app)).base_url == app.config.ai_base_url
