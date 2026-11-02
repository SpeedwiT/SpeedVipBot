"""Persian/English translations. `t(lang, key)` returns the string (falls back to Persian, then the key)."""

from __future__ import annotations

LANGS = ("fa", "en")
DEFAULT = "fa"

# key -> {fa, en}
STR: dict[str, dict[str, str]] = {
    # nav / common
    "home": {"fa": "خانه", "en": "Home"},
    "login_register": {"fa": "ورود / ثبت‌نام", "en": "Sign in"},
    "my_account": {"fa": "حساب من", "en": "My account"},
    "admin": {"fa": "مدیریت", "en": "Admin"},
    "wallet": {"fa": "کیف پول", "en": "Wallet"},
    "logout": {"fa": "خروج", "en": "Logout"},
    "support": {"fa": "پشتیبانی", "en": "Support"},
    "buy": {"fa": "خرید", "en": "Buy"},
    "view_buy": {"fa": "مشاهده و خرید →", "en": "View & buy →"},
    "all": {"fa": "همه →", "en": "All →"},
    "back_home": {"fa": "بازگشت به خانه →", "en": "Back home →"},
    "toman": {"fa": "تومان", "en": "Toman"},
    "unlimited": {"fa": "نامحدود", "en": "Unlimited"},
    "cancel": {"fa": "انصراف", "en": "Cancel"},
    "save": {"fa": "ذخیره", "en": "Save"},
    # product kinds
    "kind_vpn": {"fa": "خرید اشتراک VPN", "en": "VPN Plans"},
    "kind_vps": {"fa": "سرور مجازی", "en": "VPS Servers"},
    "kind_domain": {"fa": "ثبت دامنه", "en": "Domains"},
    "kind_reseller": {"fa": "پنل نمایندگی", "en": "Reseller"},
    "kind_virtual": {"fa": "خدمات مجازی", "en": "Virtual Services"},
    "kind_vpn_d": {"fa": "کانفیگ پرسرعت و پایدار با تحویل آنی", "en": "Fast, stable configs delivered instantly"},
    "kind_vps_d": {"fa": "سرور اختصاصی با دیتاسنترهای متنوع", "en": "Dedicated servers, many datacenters"},
    "kind_domain_d": {"fa": "ثبت و تمدید انواع پسوند دامنه", "en": "Register & renew any TLD"},
    "kind_reseller_d": {"fa": "پنل اختصاصی برای فروش به مشتریان شما", "en": "Your own panel to resell"},
    "kind_virtual_d": {"fa": "شماره مجازی، اکانت‌ها و خدمات دیگر", "en": "Numbers, accounts & more"},
    # home
    "hero_note": {"fa": "تحویل آنی · پشتیبانی ۲۴ ساعته · پایدار و امن",
                  "en": "Instant delivery · 24/7 support · secure & stable"},
    "hero_title2": {"fa": "فروشگاه هوشمند و سریع", "en": "Smart & fast store"},
    "tagline": {"fa": "خرید آنی و خودکار کانفیگ پرسرعت، سرور مجازی، دامنه و شماره مجازی",
                "en": "Instant, automated VPN configs, VPS, domains and virtual numbers"},
    "start_buying": {"fa": "شروع خرید", "en": "Start buying"},
    "view_products": {"fa": "مشاهده محصولات", "en": "Browse products"},
    "f_instant": {"fa": "تحویل آنی", "en": "Instant delivery"},
    "f_secure": {"fa": "امن و پایدار", "en": "Secure & stable"},
    "f_support": {"fa": "پشتیبانی ۲۴/۷", "en": "24/7 support"},
    "categories": {"fa": "دسته‌بندی محصولات", "en": "Product categories"},
    "categories_d": {"fa": "هر چیزی که نیاز داری، با چند کلیک و تحویل خودکار",
                     "en": "Everything you need — a few clicks, auto delivery"},
    "no_products": {"fa": "هنوز محصولی برای فروش ثبت نشده است.", "en": "No products yet."},
    "my_order": {"fa": "سفارش من", "en": "My order"},
    "active": {"fa": "فعال", "en": "Active"},
    "volume": {"fa": "حجم", "en": "Data"},
    "duration": {"fa": "مدت", "en": "Duration"},
    "status": {"fa": "وضعیت", "en": "Status"},
    "delivered": {"fa": "تحویل شده", "en": "Delivered"},
    "step1": {"fa": "انتخاب محصول", "en": "Pick a product"},
    "step2": {"fa": "پرداخت کارت‌به‌کارت", "en": "Pay card-to-card"},
    "step3": {"fa": "تحویل خودکار", "en": "Auto delivery"},
    "step4": {"fa": "اتصال و استفاده", "en": "Connect & use"},
    "stats_users": {"fa": "کاربر فعال", "en": "Active users"},
    "stats_orders": {"fa": "سفارش موفق", "en": "Orders delivered"},
    "stats_uptime": {"fa": "آپتایم", "en": "Uptime"},
    # shop / product
    "concurrent": {"fa": "کاربر همزمان", "en": "Devices"},
    "price": {"fa": "قیمت", "en": "Price"},
    "buy_now": {"fa": "خرید آنی", "en": "Buy now"},
    "login_buy": {"fa": "ورود و خرید", "en": "Sign in & buy"},
    "p_instant": {"fa": "تحویل خودکار و آنی", "en": "Automatic instant delivery"},
    "p_secure": {"fa": "پرداخت امن کارت‌به‌کارت", "en": "Secure card-to-card payment"},
    "p_support": {"fa": "پشتیبانی کامل", "en": "Full support"},
    "not_found": {"fa": "محصول پیدا نشد", "en": "Product not found"},
    "search_country": {"fa": "جست‌وجوی کشور", "en": "Search country"},
    # checkout
    "confirm_purchase": {"fa": "تأیید خرید", "en": "Confirm purchase"},
    "amount": {"fa": "مبلغ", "en": "Amount"},
    "your_balance": {"fa": "موجودی شما", "en": "Your balance"},
    "config_name": {"fa": "نام کانفیگ (اختیاری)", "en": "Config name (optional)"},
    "pay_deliver": {"fa": "پرداخت و تحویل آنی", "en": "Pay & deliver"},
    "topup_and_buy": {"fa": "شارژ کیف پول و خرید", "en": "Top up & buy"},
    "buy_via_support": {"fa": "خرید از طریق پشتیبانی", "en": "Buy via support"},
    # account
    "welcome": {"fa": "خوش آمدی", "en": "Welcome"},
    "wallet_balance": {"fa": "موجودی کیف پول", "en": "Wallet balance"},
    "topup_wallet": {"fa": "شارژ کیف پول", "en": "Top up wallet"},
    "my_services": {"fa": "سرویس‌های من", "en": "My services"},
    "no_services": {"fa": "هنوز سرویسی نداری.", "en": "No services yet."},
    "start_buying_link": {"fa": "شروع خرید →", "en": "Start buying →"},
    "type": {"fa": "نوع", "en": "Type"},
    "expiry": {"fa": "انقضا", "en": "Expires"},
    "connect_qr": {"fa": "لینک اتصال و QR", "en": "Connection link & QR"},
    "recent_txns": {"fa": "تراکنش‌های اخیر", "en": "Recent transactions"},
    "no_txns": {"fa": "تراکنشی نیست.", "en": "No transactions."},
    "sub_link": {"fa": "لینک اشتراک (Subscription)", "en": "Subscription link"},
    "copy": {"fa": "کپی", "en": "Copy"},
    "copied": {"fa": "کپی شد", "en": "Copied"},
    "scan_qr": {"fa": "در اپ کلاینت، QR را اسکن یا لینک را وارد کنید",
                "en": "Scan the QR or paste the link in your client app"},
    "configs": {"fa": "کانفیگ‌ها", "en": "Configs"},
    "preparing": {"fa": "سرویس در حال ساخت روی سرور است؛ چند لحظه دیگر لینک اتصال اینجا نمایش داده می‌شود.",
                  "en": "Your service is being created on the server; the link will appear here shortly."},
    "refresh": {"fa": "به‌روزرسانی", "en": "Refresh"},
    "order_done": {"fa": "خرید انجام شد! سرویس در حال آماده‌سازی است.",
                   "en": "Purchase complete! Your service is being prepared."},
    "status_active": {"fa": "فعال", "en": "Active"},
    "status_pending": {"fa": "در حال آماده‌سازی", "en": "Preparing"},
    "status_failed": {"fa": "ناموفق", "en": "Failed"},
    "status_expired": {"fa": "منقضی", "en": "Expired"},
    # topup
    "topup_title": {"fa": "شارژ کیف پول", "en": "Top up wallet"},
    "topup_desc": {"fa": "مبلغ را به یکی از کارت‌های زیر واریز کرده و رسید را بفرستید.",
                   "en": "Transfer to one of the cards below and upload the receipt."},
    "amount_toman": {"fa": "مبلغ (تومان)", "en": "Amount (Toman)"},
    "receipt_img": {"fa": "تصویر رسید (اختیاری)", "en": "Receipt image (optional)"},
    "submit_topup": {"fa": "ثبت درخواست شارژ", "en": "Submit top-up"},
    "no_cards": {"fa": "کارتی ثبت نشده است.", "en": "No cards configured."},
    "topup_submitted": {"fa": "درخواست شارژ ثبت شد", "en": "Top-up request submitted"},
    "topup_submitted_d": {"fa": "پس از تأیید پشتیبانی به کیف پول شما اضافه می‌شود.",
                          "en": "It will be added to your wallet after approval."},
    # login
    "welcome_to": {"fa": "خوش آمدید", "en": "Welcome to"},
    "login_sub": {"fa": "ورود یا ثبت‌نام برای خرید و مدیریت سرویس‌ها",
                  "en": "Sign in or register to buy and manage services"},
    "continue_google": {"fa": "ادامه با گوگل", "en": "Continue with Google"},
    "continue_telegram": {"fa": "ورود با تلگرام", "en": "Continue with Telegram"},
    "or_email": {"fa": "یا با ایمیل", "en": "or with email"},
    "name": {"fa": "نام شما", "en": "Your name"},
    "email": {"fa": "ایمیل", "en": "Email"},
    "password": {"fa": "رمز عبور", "en": "Password"},
    "sign_in": {"fa": "ورود", "en": "Sign in"},
    "sign_up": {"fa": "ثبت‌نام", "en": "Sign up"},
    "no_account": {"fa": "حساب ندارید؟", "en": "No account?"},
    "have_account": {"fa": "حساب دارید؟", "en": "Have an account?"},
    # footer
    "products": {"fa": "محصولات", "en": "Products"},
    "access": {"fa": "دسترسی", "en": "Access"},
    "rights": {"fa": "همه‌ی حقوق محفوظ است.", "en": "All rights reserved."},
    # license gate
    "license_needed": {"fa": "این وب‌سایت هنوز فعال نشده است", "en": "This website is not activated yet"},
    "license_needed_d": {"fa": "برای راه‌اندازی فروشگاه، لایسنس وب‌سایت باید توسط فروشنده برای شما فعال شود. پس از فعال‌سازی، سایت بلافاصله در دسترس خواهد بود.",
                          "en": "To launch the store, the website license must be enabled for you by the seller. Once enabled, the site becomes available instantly."},
    "license_step_buy": {"fa": "خرید لایسنس وب‌سایت از داخل ربات", "en": "Buy the website license inside the bot"},
    "license_step_enable": {"fa": "فعال‌سازی آنی توسط فروشنده", "en": "Instant activation by the seller"},
    "license_step_live": {"fa": "فروشگاه شما آماده بهره‌برداری", "en": "Your store goes live"},
    "contact_support": {"fa": "ارتباط با پشتیبانی", "en": "Contact support"},
    # forgot / reset password
    "forgot_password": {"fa": "فراموشی رمز عبور", "en": "Forgot password"},
    "forgot_q": {"fa": "رمز را فراموش کرده‌اید؟", "en": "Forgot your password?"},
    "forgot_intro": {"fa": "ایمیل حساب خود را وارد کنید تا لینک بازنشانی رمز برایتان ارسال شود.",
                     "en": "Enter your account email and we'll send you a reset link."},
    "forgot_sent": {"fa": "اگر این ایمیل ثبت شده باشد، لینک بازنشانی ارسال شد. صندوق ورودی خود را بررسی کنید.",
                    "en": "If that email exists, a reset link has been sent. Check your inbox."},
    "forgot_no_smtp": {"fa": "ارسال ایمیل روی این سرور پیکربندی نشده است؛ لطفاً با پشتیبانی در تماس باشید.",
                       "en": "Email sending is not configured on this server; please contact support."},
    "send_reset_link": {"fa": "ارسال لینک بازنشانی", "en": "Send reset link"},
    "reset_password": {"fa": "تعیین رمز جدید", "en": "Set a new password"},
    "new_password": {"fa": "رمز عبور جدید", "en": "New password"},
    "reset_cta": {"fa": "ثبت رمز جدید", "en": "Save new password"},
    "reset_invalid": {"fa": "این لینک نامعتبر یا منقضی شده است.", "en": "This link is invalid or has expired."},
    "back_to_login": {"fa": "بازگشت به ورود", "en": "Back to sign in"},
}


def t(lang: str, key: str) -> str:
    entry = STR.get(key)
    if not entry:
        return key
    return entry.get(lang) or entry.get(DEFAULT) or key


def get_lang(value: str | None) -> str:
    return value if value in LANGS else DEFAULT


def direction(lang: str) -> str:
    return "rtl" if lang == "fa" else "ltr"
