"""Website support: tickets (shared with the bot) and the AI chat widget endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from web.core.templating import page
from web.db.session import get_session
from web.services import aichat, support

router = APIRouter()


def _require(request: Request) -> RedirectResponse | None:
    if getattr(request.state, "user", None) is None:
        request.session["next"] = str(request.url.path)
        return RedirectResponse("/login", status_code=303)
    return None


@router.get("/support", response_class=HTMLResponse)
async def support_home(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    tickets = await support.my_tickets(session, request.state.user.id)
    return page(request, "support/list.html", tickets=tickets)


@router.post("/support", response_class=HTMLResponse)
async def support_create(request: Request, subject: str = Form(...), message: str = Form(...),
                         session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    user = request.state.user
    if not (subject.strip() and message.strip()):
        return RedirectResponse("/support?error=empty", status_code=303)
    ticket = await support.create(session, user_id=user.id, subject=subject, message=message)
    await session.commit()
    with __import__("contextlib").suppress(Exception):
        await support.notify_owner_new(ticket, user_name=user.full_name or str(user.id))
    return RedirectResponse(f"/support/{ticket.id}", status_code=303)


@router.get("/support/{ticket_id:int}", response_class=HTMLResponse)
async def support_thread(ticket_id: int, request: Request, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    ticket, messages = await support.thread(session, ticket_id, request.state.user.id)
    if ticket is None:
        return RedirectResponse("/support", status_code=303)
    return page(request, "support/thread.html", ticket=ticket, messages=messages, is_open=support.is_open(ticket))


@router.post("/support/{ticket_id:int}", response_class=HTMLResponse)
async def support_reply(ticket_id: int, request: Request, message: str = Form(...),
                        session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    if message.strip():
        await support.reply(session, ticket_id=ticket_id, user_id=request.state.user.id, message=message)
        await session.commit()
    return RedirectResponse(f"/support/{ticket_id}", status_code=303)


@router.post("/support/ai")
async def support_ai(request: Request):
    """AI chat widget endpoint. Accepts {message, history:[{role,content}]} and returns {reply}."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "bad_request"}, status_code=400)
    question = str(body.get("message") or "").strip()[:2000]
    if not question:
        return JSONResponse({"error": "empty"}, status_code=400)
    history = []
    for m in (body.get("history") or [])[-8:]:
        role = m.get("role")
        content = str(m.get("content") or "")[:2000]
        if role in ("user", "assistant") and content:
            history.append({"role": role, "content": content})
    user = getattr(request.state, "user", None)
    name = (user.full_name if user else "") or "کاربر سایت"
    reply = await aichat.chat(history, question, customer_name=name, customer_id=user.id if user else 0)
    if reply is None:
        return JSONResponse({"reply": None, "off": True})
    return JSONResponse({"reply": reply})
