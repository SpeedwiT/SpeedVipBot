"""Jinja environment with language-aware money/format filters and per-page globals."""

from __future__ import annotations

from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from web.core import money
from web.core.i18n import direction, get_lang
from web.core.i18n import t as translate
from web.services.store import KIND_META, SHOP_KINDS, blurb, type_label

templates = Jinja2Templates(directory="web/templates")


def _lang_of(ctx) -> str:
    return get_lang(ctx.get("lang"))


@pass_context
def _toman(ctx, amount):
    money.set_lang(_lang_of(ctx))
    return money.toman(amount)


@pass_context
def _gb(ctx, v):
    money.set_lang(_lang_of(ctx))
    return money.gb(v)


@pass_context
def _days(ctx, v):
    money.set_lang(_lang_of(ctx))
    return money.days(v)


@pass_context
def _fa(ctx, v):
    return money.fa_digits(v) if _lang_of(ctx) == "fa" else str(v)


@pass_context
def _blurb(ctx, product):
    return blurb(product, _lang_of(ctx))


@pass_context
def _type_label(ctx, kind):
    return type_label(kind, _lang_of(ctx))


templates.env.filters["toman"] = _toman
templates.env.filters["gb"] = _gb
templates.env.filters["days"] = _days
templates.env.filters["fa"] = _fa
templates.env.filters["blurb"] = _blurb
templates.env.filters["type_label"] = _type_label


def page(request: Request, name: str, **ctx):
    lang = get_lang(getattr(request.state, "lang", None))
    base = {
        "request": request,
        "lang": lang,
        "dir": direction(lang),
        "theme": getattr(request.state, "theme", "dark"),
        "t": lambda key: translate(lang, key),
        "kind_meta": KIND_META,
        "shop_kinds": ctx.pop("shop_kinds", SHOP_KINDS),
        "current_user": getattr(request.state, "user", None),
        "is_admin": getattr(request.state, "is_admin", False),
        "brand": getattr(request.state, "brand", {}),
    }
    base.update(ctx)
    return templates.TemplateResponse(name, base)
