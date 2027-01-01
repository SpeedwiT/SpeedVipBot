"""The AI support knowledge base, built live from the database on each request (cached ~60 s).

It contains the shop's real catalogue (categories, products, prices, limits, specs, domain TLD
prices), the custom VPN plan formula, test-account terms, payment methods and top-up limits, the
referral percent, support/tutorial contacts, tutorial titles, the admin-written extra knowledge
(`K.AI_EXTRA_PROMPT`) and a fixed how-to / troubleshooting guide.
"""

from __future__ import annotations

import contextlib
import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.core.context import App
from app.db.enums import ProductKind
from app.db.models import Category, DomainTld, PaymentCard, Product, Tutorial
from app.services import vpn
from app.services.settings import K
from app.utils.jalali import jdate_long
from app.utils.text import money

logger = logging.getLogger(__name__)

CACHE_KEY = "vipbot:ai:knowledge"
CACHE_TTL = 60
MAX_ITEMS_PER_SECTION = 80
MAX_KNOWLEDGE_CHARS = 60_000

KIND_TITLES = {
    ProductKind.VPN.value: "سرویس‌های VPN (کانفیگ V2Ray/Xray)",
    ProductKind.VPS.value: "سرور مجازی (VPS)",
    ProductKind.RESELLER.value: "پنل نمایندگی",
    ProductKind.VIRTUAL.value: "خدمات مجازی (تلگرام پریمیوم، اشتراک هوش مصنوعی و ...)",
}

SPEC_LABELS = {
    "cpu": "پردازنده",
    "ram": "رم",
    "disk": "دیسک",
    "storage": "دیسک",
    "bandwidth": "ترافیک",
    "traffic": "ترافیک",
    "location": "لوکیشن",
    "os": "سیستم‌عامل",
    "port": "پورت",
    "ip": "IP",
    "users": "تعداد کاربر",
    "max_users": "سقف کاربر",
    "data_gb": "حجم کل",
    "panel": "نوع پنل",
    "input_prompt": "اطلاعات لازم از خریدار",
}

GUIDE = """\
## راهنمای استفاده از ربات (منوها)
- خرید اشتراک VPN: منوی «خرید اشتراک 🛒» ← انتخاب دسته ← انتخاب پلن ← (در صورت داشتن کد تخفیف: «استفاده از کد تخفیف 🏷») ← خرید. مبلغ از موجودی کیف پول کسر می‌شود و لینک اشتراک/کانفیگ و QR کد بلافاصله تحویل داده می‌شود.
- همه‌ی خریدها و تمدیدها با موجودی «کیف پول 💳» انجام می‌شود؛ اگر موجودی کافی نباشد، ربات دکمه‌ی شارژ به اندازه‌ی کسری را نشان می‌دهد.
- «اکانت تست 🔑»: دریافت اکانت آزمایشی رایگان (در صورت فعال بودن، طبق شرایط بخش اکانت تست).
- «سرویس‌های من 🌍»: مشاهده‌ی وضعیت، حجم و زمان باقی‌مانده، لینک اشتراک و QR کد هر سرویس.
- «تمدید سرویس ⏳»: تمدید سرویس‌ها. قبل از پایان هر سرویس، یادآوری انقضا خودکار ارسال می‌شود.
- «خرید سرور مجازی 🖥»: خرید VPS؛ درخواست‌های مدیریت سرور (ری‌استارت، خاموش/روشن، نصب مجدد سیستم‌عامل، تغییر تنظیمات، گزارش مشکل) از صفحه‌ی همان سرور در «سرویس‌های من» ثبت می‌شود.
- «خرید دامنه 🌐»: ثبت دامنه؛ پس از ثبت، نیم‌سرورها (Nameserver) از صفحه‌ی سرویس دامنه ارسال می‌شود.
- «خرید پنل نمایندگی 💎»: خرید اکانت نمایندگی روی پنل اختصاصی.
- «زیرمجموعه گیری 👥»: دریافت لینک دعوت و پورسانت از خرید دعوت‌شده‌ها.
- «پشتیبانی ☎️» ← «سیستم تیکت 🎟» (ثبت تیکت با اولویت؛ پاسخ در همین ربات ارسال می‌شود و کاربر می‌تواند روی پیام پاسخ Reply بزند) یا «پشتیبان هوشمند 🤖».
- «آموزش 📚»: آموزش‌های تصویری و متنی.

## کانفیگ و لینک اشتراک
- کانفیگ یک لینک است که با vless:// یا vmess:// یا trojan:// شروع می‌شود و در برنامه‌ی مخصوص وارد می‌شود.
- لینک اشتراک (Subscription) یک لینک https:// است که همه‌ی کانفیگ‌های سرویس را با هم اضافه می‌کند و با «به‌روزرسانی اشتراک» کانفیگ‌های جدید را می‌گیرد. استفاده از لینک اشتراک پیشنهاد می‌شود.

## برنامه‌های پیشنهادی
- اندروید: v2rayNG، Hiddify
- آیفون و آیپد: Streisand، V2Box، Hiddify
- ویندوز: v2rayN، Hiddify
- مک: V2Box، Hiddify
- لینوکس: Hiddify

## آموزش اتصال
- اندروید (v2rayNG): لینک را کپی کنید ← در برنامه «+» بالای صفحه ← «Import config from Clipboard» ← کانفیگ را انتخاب و دکمه‌ی اتصال (V) پایین صفحه را بزنید. برای لینک اشتراک: منو ← «Subscription group setting» ← «+» ← لینک را در URL بگذارید و ذخیره کنید ← از منوی سه‌نقطه «Update subscription».
- اندروید/ویندوز/مک (Hiddify): «+» یا «New Profile» ← «Add from clipboard» ← دکمه‌ی بزرگ اتصال.
- آیفون (Streisand یا V2Box): لینک را کپی کنید ← برنامه را باز کنید (معمولاً لینک را خودش تشخیص می‌دهد) یا «+» ← «Import from Clipboard»/«Add Subscription» ← اتصال را روشن و اجازه‌ی افزودن VPN را تأیید کنید.
- ویندوز (v2rayN): لینک را کپی کنید ← «Servers» ← «Import bulk URLs from clipboard» (یا Ctrl+V) ← کانفیگ را انتخاب کنید ← پایین برنامه «System proxy» را روی «Set system proxy» بگذارید. برای لینک اشتراک: «Subscription group» ← «Subscription group setting» ← Add ← «Update subscription». اگر برنامه‌ای از پروکسی سیستم استفاده نمی‌کند، حالت TUN را روشن کنید (Run as administrator).

## عیب‌یابی اتصال (به ترتیب امتحان شود)
1. اینترنت بدون VPN وصل باشد.
2. تاریخ و ساعت دستگاه روی حالت خودکار باشد؛ اختلاف ساعت بیش از یکی دو دقیقه باعث قطعی (به‌خصوص در VMess) می‌شود.
3. لینک اشتراک را به‌روزرسانی کنید (Update subscription) یا کانفیگ را دوباره وارد کنید.
4. کانفیگ یا لوکیشن دیگری از لیست را امتحان کنید (در v2rayNG با «Test real delay» کانفیگ‌های سالم را پیدا کنید).
5. شبکه را عوض کنید (وای‌فای ↔ دیتای موبایل)؛ گاهی یک اپراتور یا شبکه محدودیت دارد.
6. برنامه را به آخرین نسخه به‌روز کنید و برنامه‌های VPN/پروکسی دیگر را ببندید.
7. حجم و زمان باقی‌مانده و تعداد کاربر هم‌زمان سرویس را در «سرویس‌های من» بررسی کنید.
- خطاهای timeout، context deadline exceeded یا پینگ -1 معمولاً یعنی سرور روی آن شبکه در دسترس نیست؛ مراحل 4 و 5 را امتحان کنید و اگر حل نشد تیکت ثبت شود (همراه با نام سرویس، دستگاه و برنامه، اپراتور اینترنت و اسکرین‌شات خطا).

## سرور مجازی: اتصال با SSH
- ویندوز 10 و 11: در PowerShell دستور ssh root@IP (به جای IP آدرس سرور؛ اگر پورت SSH غیر از 22 است: ssh -p PORT root@IP). برنامه‌های گرافیکی: PuTTY، MobaXterm، Termius.
- مک و لینوکس: در Terminal دستور ssh root@IP. اندروید و آیفون: Termius.
- اولین بار سؤال fingerprint را با yes تأیید کنید. هنگام تایپ رمز چیزی نمایش داده نمی‌شود و این طبیعی است.
- کارهای اولیه (اوبونتو): تغییر رمز با passwd، به‌روزرسانی با apt update && apt upgrade -y.
- Connection timed out: IP یا پورت اشتباه است، سرور خاموش است یا فایروال پورت SSH را بسته است. Connection refused: سرویس SSH روی آن پورت اجرا نیست. Permission denied: نام کاربری یا رمز اشتباه است.
- فراموشی رمز، نصب مجدد سیستم‌عامل یا قطعی کامل سرور: از صفحه‌ی سرور در «سرویس‌های من» درخواست ثبت شود یا تیکت با IP سرور ثبت شود.

## دامنه و DNS
- برای وصل کردن دامنه به سرور، یک رکورد A با مقدار IP سرور بسازید (برای www رکورد A یا CNAME).
- تغییر نیم‌سرور (Nameserver) ممکن است 24 تا 48 ساعت طول بکشد تا همه‌جا اعمال شود؛ تغییر رکوردها معمولاً سریع‌تر است.
- برای استفاده از Cloudflare، نیم‌سرورهایی را که Cloudflare می‌دهد روی دامنه تنظیم کنید.

## پنل نمایندگی (روال کلی)
- وارد پنل شوید ← بخش کاربران ← کاربر جدید بسازید، حجم و مدت را تعیین و ذخیره کنید ← لینک اشتراک یا QR کد را برای مشتری بفرستید.
- اگر مشتری وصل نمی‌شود: فعال بودن کاربر، حجم و تاریخ انقضا را بررسی کنید و بخواهید اشتراک را به‌روزرسانی کند.
"""


def _days(value: int) -> str:
    return f"{value} روز" if value else "نامحدود"


def _gb(value: int) -> str:
    return f"{value} گیگ" if value else "نامحدود"


def _users(value: int) -> str:
    return f"{value} کاربر" if value else "نامحدود"


def _specs(specs: dict[str, Any] | None) -> str:
    if not isinstance(specs, dict) or not specs:
        return ""
    parts = []
    for key, value in specs.items():
        if value in (None, "", [], {}):
            continue
        label = SPEC_LABELS.get(str(key).lower(), str(key))
        if isinstance(value, (list, tuple)):
            value = "، ".join(str(v) for v in value)
        parts.append(f"{label}: {value}")
    return "، ".join(parts)


def _stock(product: Product) -> str:
    if product.stock is not None and product.stock <= 0:
        return " | ناموجود"
    return ""


def _product_line(product: Product) -> str:
    line = f"- {product.title}: قیمت {money(product.price)}"
    if product.kind == ProductKind.VPN.value:
        line += f" | حجم: {_gb(product.data_gb)} | مدت: {_days(product.days)} | کاربر هم‌زمان: {_users(product.user_limit)}"
    else:
        specs = _specs(product.specs)
        if specs:
            line += f" | مشخصات: {specs}"
        if product.days:
            line += f" | مدت: {_days(product.days)}"
    line += _stock(product)
    if product.description:
        line += f" | توضیح: {' '.join(product.description.split())[:300]}"
    return line


def _limited(lines: list[str]) -> list[str]:
    if len(lines) <= MAX_ITEMS_PER_SECTION:
        return lines
    return [*lines[:MAX_ITEMS_PER_SECTION], f"- … و {len(lines) - MAX_ITEMS_PER_SECTION} مورد دیگر"]


async def _catalog(app: App) -> dict[str, list[str]]:
    async with app.session_factory() as session:
        categories = (
            await session.execute(
                select(Category).where(Category.is_active.is_(True)).order_by(Category.sort_order, Category.id)
            )
        ).scalars().all()
        products = (
            await session.execute(
                select(Product).where(Product.is_active.is_(True)).order_by(Product.sort_order, Product.id)
            )
        ).scalars().all()
    active_categories = {c.id: c for c in categories}
    inactive_category = object()
    grouped: dict[str, dict[Any, list[Product]]] = defaultdict(lambda: defaultdict(list))
    for product in products:
        if product.category_id is not None and product.category_id not in active_categories:
            grouped[product.kind][inactive_category].append(product)
            continue
        grouped[product.kind][product.category_id].append(product)

    sections: dict[str, list[str]] = {}
    for kind in KIND_TITLES:
        lines: list[str] = []
        by_category = grouped.get(kind, {})
        for category in categories:
            if category.kind != kind or category.id not in by_category:
                continue
            title = f"{category.title}"
            if category.description:
                title += f" — {' '.join(category.description.split())[:200]}"
            lines.append(f"دسته «{title}»:")
            lines.extend(_limited([_product_line(p) for p in by_category[category.id]]))
        if None in by_category:
            lines.append("سایر پلن‌ها:")
            lines.extend(_limited([_product_line(p) for p in by_category[None]]))
        sections[kind] = lines
    return sections


async def _domains(app: App) -> list[str]:
    async with app.session_factory() as session:
        tlds = (
            await session.execute(select(DomainTld).where(DomainTld.is_active.is_(True)).order_by(DomainTld.tld))
        ).scalars().all()
    return _limited(
        [f"- .{t.tld}: ثبت {money(t.register_price)} در سال | تمدید {money(t.renew_price)} در سال" for t in tlds]
    )


async def _tutorial_titles(app: App) -> list[str]:
    async with app.session_factory() as session:
        rows = (
            await session.execute(
                select(Tutorial.title).where(Tutorial.is_active.is_(True)).order_by(Tutorial.sort_order, Tutorial.id)
            )
        ).scalars().all()
    return [f"- {title}" for title in rows]


async def _has_cards(app: App) -> bool:
    async with app.session_factory() as session:
        row = (
            await session.execute(select(PaymentCard.id).where(PaymentCard.is_active.is_(True)).limit(1))
        ).scalar_one_or_none()
    return row is not None


async def generate(app: App) -> str:
    """Build the knowledge text from the current database state (no cache)."""
    s = await app.settings.all()
    catalog = await _catalog(app)
    out: list[str] = []

    out.append(f"# دانش‌نامه‌ی فروشگاه {s[K.SHOP_NAME]}")
    out.append(f"- نام فروشگاه/ربات: {s[K.SHOP_NAME]}")
    out.append(f"- تاریخ امروز: {jdate_long(datetime.now(timezone.utc), app.config.tz)}")
    out.append(f"- آیدی پشتیبانی: {s[K.SUPPORT_USERNAME] or 'ثبت نشده (فقط از طریق تیکت)'}")
    channel = s[K.TUTORIAL_CHANNEL]
    out.append(f"- کانال آموزش‌ها: {channel or 'ثبت نشده'}")
    out.append("- همه‌ی قیمت‌ها به تومان است.")

    # ---- VPN ----
    out.append(f"\n## {KIND_TITLES[ProductKind.VPN.value]}")
    out.extend(catalog.get(ProductKind.VPN.value) or ["- در حال حاضر پلن فعالی ثبت نشده است."])
    if s[K.VPN_CUSTOM_ENABLED]:
        out.append("\n### پلن دلخواه (حجم و مدت انتخابی)")
        out.append(
            f"- قیمت = (حجم به گیگ × {money(s[K.VPN_PRICE_PER_GB])}) + (تعداد روز × {money(s[K.VPN_PRICE_PER_DAY])})"
        )
        out.append(
            f"- حجم مجاز: {s[K.VPN_CUSTOM_MIN_GB]} تا {s[K.VPN_CUSTOM_MAX_GB]} گیگ | "
            f"مدت مجاز: {s[K.VPN_CUSTOM_MIN_DAYS]} تا {s[K.VPN_CUSTOM_MAX_DAYS]} روز"
        )
        example_gb, example_days = 50, 30
        example = example_gb * int(s[K.VPN_PRICE_PER_GB]) + example_days * int(s[K.VPN_PRICE_PER_DAY])
        out.append(f"- مثال: {example_gb} گیگ و {example_days} روز = {money(example)}")
    else:
        out.append("\n- پلن دلخواه (حجم و مدت انتخابی) در حال حاضر فعال نیست.")
    out.append("\n### اکانت تست")
    if s[K.TEST_ENABLED]:
        out.append(
            f"- رایگان و فقط یک‌بار برای هر کاربر: {vpn.fmt_volume(float(s[K.TEST_DATA_GB] or 0))} حجم و {vpn.fmt_duration(float(s[K.TEST_DAYS] or 0))} اعتبار، "
            "از منوی «اکانت تست 🔑»."
        )
    else:
        out.append("- اکانت تست در حال حاضر فعال نیست.")

    # ---- VPS ----
    out.append(f"\n## {KIND_TITLES[ProductKind.VPS.value]}")
    out.extend(catalog.get(ProductKind.VPS.value) or ["- در حال حاضر پلن فعالی ثبت نشده است."])
    versions = s[K.VPS_OS_VERSIONS] or []
    if versions:
        out.append(f"- سیستم‌عامل‌های قابل نصب: {'، '.join('Ubuntu ' + str(v) for v in versions)}")

    # ---- domains ----
    out.append("\n## دامنه")
    if s[K.DOMAIN_ENABLED]:
        domains = await _domains(app)
        out.extend(domains or ["- پسوند فعالی ثبت نشده است."])
    else:
        out.append("- ثبت دامنه در حال حاضر فعال نیست.")

    # ---- reseller ----
    out.append(f"\n## {KIND_TITLES[ProductKind.RESELLER.value]}")
    if s[K.RESELLER_INFO]:
        out.append(f"- {' '.join(str(s[K.RESELLER_INFO]).split())}")
    out.extend(catalog.get(ProductKind.RESELLER.value) or ["- در حال حاضر پلن فعالی ثبت نشده است."])

    # ---- virtual services ----
    out.append(f"\n## {KIND_TITLES[ProductKind.VIRTUAL.value]}")
    out.append("- از منوی «خدمات مجازی ✨»؛ پس از پرداخت از کیف پول، سفارش توسط پشتیبانی تحویل داده می‌شود و در «سرویس‌های من» قابل پیگیری است.")
    out.extend(catalog.get(ProductKind.VIRTUAL.value) or ["- در حال حاضر محصولی ثبت نشده است."])

    # ---- payments ----
    out.append("\n## پرداخت و کیف پول")
    methods = []
    if s[K.CARD_ENABLED] and await _has_cards(app):
        methods.append("کارت به کارت (پس از ارسال تصویر رسید و تأیید مدیر)")
    if s[K.CUBEPAY_ENABLED] and s[K.CUBEPAY_TOKEN]:
        methods.append("کارت به کارت با تایید خودکار (واریز دقیق همان مبلغ فاکتور، بدون ارسال رسید؛ شارژ خودکار ظرف چند دقیقه)")
    if s[K.ZARINPAL_ENABLED] and s[K.ZARINPAL_MERCHANT]:
        methods.append("پرداخت آنلاین با درگاه زرین‌پال")
    if s[K.NOWPAYMENTS_ENABLED] and s[K.NOWPAYMENTS_API_KEY]:
        currencies = "، ".join(str(c).upper() for c in s[K.NOWPAYMENTS_CURRENCIES] or [])
        methods.append("پرداخت با ارز دیجیتال" + (f" ({currencies})" if currencies else ""))
    out.append("- روش‌های شارژ کیف پول: " + ("، ".join(methods) if methods else "در حال حاضر روشی فعال نیست (از پشتیبانی بپرسید)"))
    out.append(f"- حداقل شارژ: {money(int(s[K.TOPUP_MIN]))} | حداکثر شارژ: {money(int(s[K.TOPUP_MAX]))}")
    out.append("- کد تخفیف هنگام خرید با دکمه‌ی «استفاده از کد تخفیف 🏷» وارد می‌شود.")
    out.append("- شماره کارت فقط در مرحله‌ی شارژ کیف پول نمایش داده می‌شود؛ آن را در چت اعلام نکن.")

    # ---- referral ----
    out.append("\n## زیرمجموعه‌گیری")
    if s[K.REFERRAL_ENABLED]:
        out.append(
            f"- {s[K.REFERRAL_PERCENT]}٪ از مبلغ هر خرید کاربرانی که با لینک دعوت عضو شده‌اند، به کیف پول دعوت‌کننده اضافه می‌شود "
            "(لینک دعوت در منوی «زیرمجموعه گیری 👥»)."
        )
    else:
        out.append("- سیستم زیرمجموعه‌گیری در حال حاضر فعال نیست.")

    # ---- tutorials ----
    titles = await _tutorial_titles(app)
    out.append("\n## آموزش‌های موجود در منوی «آموزش 📚»")
    out.extend(titles or ["- هنوز آموزشی منتشر نشده است."])

    # ---- admin knowledge ----
    extra = (s[K.AI_EXTRA_PROMPT] or "").strip()
    if extra:
        out.append("\n## اطلاعات تکمیلی (نوشته‌ی مدیر فروشگاه؛ معتبر و مقدم بر راهنمای عمومی)")
        out.append(extra)

    out.append("\n" + GUIDE.strip())
    text = "\n".join(out).strip()
    if len(text) > MAX_KNOWLEDGE_CHARS:
        text = text[:MAX_KNOWLEDGE_CHARS].rsplit("\n", 1)[0] + "\n…"
    return text


async def build_knowledge(app: App, *, fresh: bool = False) -> str:
    """The knowledge text, cached in Redis for CACHE_TTL seconds (shared by all processes)."""
    if not fresh:
        try:
            cached = await app.redis.get(CACHE_KEY)
        except Exception:
            cached = None
        if cached:
            return cached.decode() if isinstance(cached, bytes) else str(cached)
    text = await generate(app)
    with contextlib.suppress(Exception):
        await app.redis.set(CACHE_KEY, text.encode(), ex=CACHE_TTL)
    return text


async def invalidate(app: App) -> None:
    with contextlib.suppress(Exception):
        await app.redis.delete(CACHE_KEY)


__all__ = ["GUIDE", "build_knowledge", "generate", "invalidate"]
