"""Business settings stored in the `settings` table, editable from the admin panel.

Every key has a default here, so a fresh database works out of the box. Secret values (gateway
keys) are stored Fernet-encrypted. Values are cached per process for a short time; `set()` clears
the local cache immediately (other processes pick the change up within CACHE_TTL seconds).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import Cipher
from app.db.compat import upsert_insert
from app.db.models import Setting

CACHE_TTL = 30.0


class K:
    """Setting keys (use these constants, never raw strings)."""

    # ---- general / UI ----
    SHOP_NAME = "shop_name"
    WELCOME_TEXT = "welcome_text"
    MAINTENANCE = "maintenance"  # only admins can use the bot
    BUTTON_COLOR_MODE = "button_color_mode"  # native | emoji | both
    COLORED_BUTTONS = "colored_buttons"  # global on/off toggle for Telegram colored buttons
    COLOR_SCHEME = "color_scheme"  # default | all_blue | all_green | blue_green | green_red | classic
    VPN_FIRST_OFFER = "vpn_first_offer"  # one-time special offer for new VPN buyers
    # Per-button overrides edited in the admin panel ("ظاهر دکمه‌ها"):
    # {normalized label: {"style": "success|primary|danger", "text": "...", "icon": "<custom emoji id>"}}
    BUTTON_THEME = "button_theme"
    RICH_UI_ENABLED = "rich_ui_enabled"  # Telegram Rich Messages (headings, bordered tables, blockquotes)
    BUTTON_LOADING_ENABLED = "button_loading_enabled"  # show brief animated emoji on button taps
    BUTTON_LOADING_EMOJI = "button_loading_emoji"  # emoji or <tg-emoji> shown while loading button target
    QR_CARD_ENABLED = "qr_card_enabled"  # deliver subscription QR codes on the designed card
    QR_BACKGROUND_FILE_ID = "qr_background_file_id"  # optional custom background photo for QR cards
    QR_BRAND_NAME = "qr_brand_name"  # brand name printed at the top of QR cards; None = shop name
    QR_SUBTITLE = "qr_subtitle"  # line under the brand name on QR cards
    EXPIRY_REMINDER_DAYS = "expiry_reminder_days"  # remind users N days before a service expires
    SUPPORT_CHAT_ID = "support_chat_id"  # group that receives tickets/receipts; None = admins' PMs
    SUPPORT_USERNAME = "support_username"  # shown to users, e.g. "@SpeedSupport"
    FORCE_JOIN_ENABLED = "force_join_enabled"
    PHONE_VERIFY_ENABLED = "phone_verify_enabled"
    PHONE_VERIFY_IRAN_ONLY = "phone_verify_iran_only"
    PHONE_VERIFIED_USERS = "phone_verified_users"
    TUNNEL_CONFIGS = "tunnel_configs"
    TG_WALLET_ENABLED = "tg_wallet_enabled"
    TG_WALLET_ADDRESS = "tg_wallet_address"
    TG_WALLET_API_KEY = "tg_wallet_api_key"
    LIVE_RATES_ENABLED = "live_rates_enabled"
    LIVE_RATES_ITEMS = "live_rates_items"
    FEEDBACK_ITEMS = "feedback_items"
    FORCE_JOIN_LEAVE_MODE = "force_join_leave_mode"  # bot_only | bot_and_vpn
    CHANNEL_WELCOME_ENABLED = "channel_welcome_enabled"  # ephemeral "Only visible to you" welcome on channel join
    CHANNEL_WELCOME_TEXT = "channel_welcome_text"
    TUTORIAL_CHANNEL = "tutorial_channel"  # e.g. "@speed_teach"; shown on the tutorials screen

    # ---- wallet / payments ----
    TOPUP_MIN = "topup_min"
    TOPUP_MAX = "topup_max"
    KYC_ENABLED = "kyc_enabled"  # card verification for large card-to-card top-ups
    KYC_THRESHOLD = "kyc_threshold"  # Toman; card top-ups above this need a verified card
    CRYPTO_MIN = "crypto_min"  # top-up limits of crypto (NowPayments) payments, Toman
    CRYPTO_MAX = "crypto_max"
    TOPUP_PRESETS = "topup_presets"
    CARD_ENABLED = "card_enabled"
    ZARINPAL_ENABLED = "zarinpal_enabled"
    ZARINPAL_MERCHANT = "zarinpal_merchant"  # secret
    ZARINPAL_SANDBOX = "zarinpal_sandbox"
    CUBEPAY_ENABLED = "cubepay_enabled"
    CUBEPAY_TOKEN = "cubepay_token"  # secret: API token from @cubepy_bot
    CUBEPAY_SHOW_CARD = "cubepay_show_card"  # show the card and exact amount inside the bot
    NOWPAYMENTS_ENABLED = "nowpayments_enabled"
    NOWPAYMENTS_API_KEY = "nowpayments_api_key"  # secret
    NOWPAYMENTS_CURRENCIES = "nowpayments_currencies"
    USD_RATE = "usd_rate"  # Toman per 1 USD used everywhere (crypto payments, dollar prices); see app.services.rates
    USD_RATE_MODE = "usd_rate_mode"  # auto (live from exchanges) | manual
    USD_RATE_MARKUP = "usd_rate_markup"  # percent added to the market rate in auto mode (may be negative)
    USD_RATE_MARKET = "usd_rate_market"  # last market price (Toman per USDT, median of the sources)
    USD_RATE_SOURCES = "usd_rate_sources"  # {source: Toman} of the last update
    USD_RATE_AT = "usd_rate_at"  # ISO time of the last update
    USD_PRICE_STEP = "usd_price_step"  # dollar prices in Toman are rounded up to this step
    INVOICE_TTL_MINUTES = "invoice_ttl_minutes"

    # ---- referral ----
    REFERRAL_ENABLED = "referral_enabled"
    REFERRAL_PERCENT = "referral_percent"  # % of every purchase by an invited user, paid to the inviter

    # ---- VPN ----
    VPN_CUSTOM_ENABLED = "vpn_custom_enabled"
    VPN_PRICE_PER_GB = "vpn_price_per_gb"
    VPN_PRICE_PER_DAY = "vpn_price_per_day"
    VPN_CUSTOM_MIN_GB = "vpn_custom_min_gb"
    VPN_CUSTOM_MAX_GB = "vpn_custom_max_gb"
    VPN_CUSTOM_MIN_DAYS = "vpn_custom_min_days"
    VPN_CUSTOM_MAX_DAYS = "vpn_custom_max_days"
    VPN_CUSTOM_PANEL_ID = "vpn_custom_panel_id"
    TEST_ENABLED = "test_enabled"
    TEST_DATA_GB = "test_data_gb"
    TEST_DAYS = "test_days"

    # ---- VPS / domains / reseller ----
    VPS_OS_VERSIONS = "vps_os_versions"  # legacy: Ubuntu-only enabled-version list (kept for migration)
    VPS_OS_OPTIONS = "vps_os_options"  # [{token, family, version, label, description, enabled}, ...]
    DOMAIN_ENABLED = "domain_enabled"
    DIAG_AUTO_HEAL = "diag_auto_heal"  # run health checks and apply safe fixes automatically
    UPDATE_AUTO_INSTALL = "update_auto_install"  # customer bots install new builds automatically (opt-in)
    UPDATE_NOTES = "update_notes"  # seller: what's new in the latest release (shown to customers on update)
    GITHUB_REPO = "github_repo"  # owner/repo for direct HTTPS updates (private or public)
    GITHUB_BRANCH = "github_branch"  # branch name for direct GitHub updates
    GITHUB_TOKEN = "github_token"  # optional GitHub PAT for private repository access (encrypted)
    MENU_DISABLED = "menu_disabled"  # main-menu button keys the owner turned off (app.services.menu_items)
    CUSTOM_MENU_BUTTONS = "custom_menu_buttons"  # admin-created main-menu buttons, categories, content & glass keys
    CUSTOM_BUTTON_UNLOCKS = "custom_button_unlocks"  # {user_id: [node_id, ...]} paid custom button subscriptions
    RULES_ENABLED = "rules_enabled"  # show bot rules acceptance screen
    RULES_FORCE = "rules_force"  # mandatory mode: block bot menus until accepted
    RULES_TEXT = "rules_text"
    RULES_BTN_TEXT = "rules_btn_text"
    RULES_BTN_COLOR = "rules_btn_color"  # green | blue | red
    RULES_BTN_EMOJI = "rules_btn_emoji"
    RULES_BTN_CUSTOM_EMOJI = "rules_btn_custom_emoji"
    RULES_ACCEPTED_USERS = "rules_accepted_users"  # list of user_ids who accepted rules
    ADMIN_PERMISSIONS = "admin_permissions"  # per-admin allowed section keys (app.services.admin_perms)
    RESELLER_INFO = "reseller_info"  # "توضیحات" text on the reseller-panel screen
    NOVA_TEST_PANEL_ENABLED = "nova_test_panel_enabled"
    NOVA_TEST_PANEL_ID = "nova_test_panel_id"
    NOVA_TEST_PANEL_GB = "nova_test_panel_gb"
    NOVA_TEST_PANEL_DAYS = "nova_test_panel_days"
    DL_ENABLED = "dl_enabled"
    DL_DEFAULT_QUOTA_MB = "dl_default_quota_mb"
    DL_MAX_FILE_MB = "dl_max_file_mb"
    DL_PLANS = "dl_plans"
    DL_USER_QUOTAS = "dl_user_quotas"
    DL_TEST_ENABLED = "dl_test_enabled"
    DL_TEST_MB = "dl_test_mb"
    DL_FREE_ENABLED = "dl_free_enabled"
    DL_FREE_COUNT = "dl_free_count"
    DL_IG_COOKIES = "dl_ig_cookies"
    DL_USER_HISTORY = "dl_user_history"


    # ---- bot (installation) license, see app.services.botlicense ----
    CREATOR_IDS = "creator_ids"  # Telegram IDs that logged in with a signed creator token (full access)
    BOT_LOCKED = "bot_locked"  # stopped by a creator (independent of the license period)
    BOT_LOCK_REASON = "bot_lock_reason"
    BOT_LICENSE_CLOCK = "bot_license_clock"  # latest server time seen (unix), against clock rollback
    BOT_REMOTE_LOCK = "bot_remote_lock"  # locked by the seller's license server ("" = not locked, else reason)
    BOT_LICENSE_CHECK = "bot_license_check"  # {"at": iso, "ok": bool, "error": str} of the last online check
    BOT_VENDOR_BOT = "bot_vendor_bot"  # customer bots: the seller's bot username (learned from the license server)
    BOT_LICENSE_VERIFIED_AT = "bot_license_verified_at"  # unix time of the last signed answer of the license server
    BOT_LICENSE_STATE = "bot_license_state"  # {"why": revoked | deleted | used, "note": str} when all codes are void
    BOT_LICENSE_SERVERS = "bot_license_servers"  # customer bots: license server addresses (learned / entered)
    LICENSE_PUBLIC_URL = "license_public_url"  # seller: public address of the license server (domain or detected IP)
    LICENSE_DETECTED_IP = "license_detected_ip"  # seller: last public IP found automatically
    # Seller's contact details, shown to customers inside the KARA app when their license is not
    # active (they need to buy a new one). Filled by the seller in the admin panel.
    LICENSE_SELLER_CONTACT = "license_seller_contact"  # {"telegram": "", "phone": "", "email": "", "site": "", "note": ""}
    LICENSE_SELLER_LEARNED = "license_seller_learned"  # the seller's contact, learned from the signed answers
    LICENSE_PRICE = "license_price"  # price of a bot license (Toman; 0 = not set)
    LICENSE_DAYS = "license_days"  # length of one bot license in days (0 = permanent)
    BOT_SHOP_INFO = "bot_shop_info"  # seller's bot: text of the «خرید ربات» screen
    VENDOR_RELAY_REQUESTS = "vendor_relay_requests"  # seller's bot: downstream admin license relay requests
    RELAY_ORDERS = "relay_orders"  # downstream admin's bot: pending customer bot-license orders sent to creator
    FESTIVAL_DISCOUNT = "festival_discount"  # timed store-wide / category-wide festival discount campaign
    UPDATE_PENDING = "update_pending"  # in-bot updater: {"id", "action", "by"} of the request being processed

    # ---- website (SpeedShop) ----
    BOT_SITE_ENABLED = "bot_site_enabled"  # customer bot: website unlocked by the seller (from the signed check)
    BOT_SITE_VERIFIED_AT = "bot_site_verified_at"  # unix time the website flag was last confirmed by a signed answer
    # Hosted (managed) tenant: its own website on the provider's server, from the signed check answer.
    MANAGED_SITE_DOMAIN = "managed_site_domain"   # domain this hosted bot's website serves on
    MANAGED_SITE_STATE = "managed_site_state"     # cert state the provider reported: ok|pending|internal|none|error
    MANAGED_SITE_SERVER_IP = "managed_site_server_ip"  # the provider server's public IP (for the A record)
    SITE_LICENSE_PRICE = "site_license_price"  # seller: price of a website add-on license (Toman; 0 = not for sale)
    SITE_LICENSE_INFO = "site_license_info"  # seller: description + install guide shown in «خرید لایسنس وب‌سایت»
    SITE_URL = "site_url"  # public URL of the running website (kept in sync by the domain/TLS flow)
    SITE_ADMIN_CODE = "site_admin_code"  # secret code for the website admin entry route (/panel/<code>)
    SITE_BRAND = "site_brand"  # website brand name (English); falls back to shop_name
    SITE_BRAND_FA = "site_brand_fa"  # website brand name in Persian (shown when the language is fa)
    SITE_FONT = "site_font"  # website Persian font key (see web.services.branding.FONTS)
    SITE_SECTIONS = "site_sections"  # {section_key: bool} toggles for optional website sections
    SITE_ENAMAD = "site_enamad"  # raw eNamad / trust-badge HTML snippet (optional)
    SITE_CONTACT = "site_contact"  # {"email","channel","shop_bot","admin"} contact settings
    SITE_LOGO_PRESET = "site_logo_preset"  # chosen preset animated logo key ("" = use uploaded site_logo)
    SITE_GOOGLE_CLIENT_ID = "site_google_client_id"  # website Google OAuth client id (set from the bot)
    SITE_GOOGLE_SECRET = "site_google_secret"  # website Google OAuth client secret (secret; set from the bot)
    BOT_USERNAME = "bot_username"  # this bot's own @username (learned from getMe); used by the website Telegram login
    BOT_OWNER = "bot_owner"  # current owner's Telegram id (reassigned by an ownership transfer; 0 = the .env admin)
    BOT_DEMOTED = "bot_demoted"  # Telegram ids demoted from admin by an ownership transfer (excluded from admins)
    BOT_TRANSFER = "bot_transfer"  # pending ownership transfer: {code, from, at}
    SERVICE_TRANSFERS = "service_transfers"  # pending service transfers: {code: {service_id, kind, from, at}}
    SITE_STATS = "site_stats"  # website hero stats: {"uptime": "99.9", "orders": 0, "users": 0, "auto": true}
    SITE_BOTTOM_NAV = "site_bottom_nav"  # website: show the glassy mobile bottom navigation bar
    SITE_ENABLED = "site_enabled"  # seller/creator: master enable/disable toggle for the website section
    MONITOR_CARD_STYLE = "monitor_card_style"  # monitoring image style: intel | cyber | mono | pro
    KEYBOARD_MODE = "keyboard_mode"  # main-menu buttons: inline (glass) | reply (persistent under keyboard)
    KEYBOARD_PERSISTENT = "keyboard_persistent"  # reply mode: keep the keyboard open (True) or let users collapse it (False)
    MANAGED_HOSTING_ENABLED = "managed_hosting_enabled"  # sell "we host your bot on our server"
    MANAGED_CAPACITY = "managed_capacity"  # max hosted bots (0 = unlimited)
    MANAGED_IMAGE = "managed_image"  # docker image the agent runs for tenants ("" = the seller's own)

    # ---- backups (feature H) ----
    BACKUP_AUTO_ENABLED = "backup_auto_enabled"  # worker creates backups automatically
    BACKUP_INTERVAL_HOURS = "backup_interval_hours"  # hours between automatic backups
    BACKUP_KEEP = "backup_keep"  # newest N backup files kept on the server (older ones are deleted)
    BACKUP_SEND = "backup_send"  # send automatic backups to Telegram
    BACKUP_CHAT_ID = "backup_chat_id"  # channel/group for backup files; None = every admin's PM
    BACKUP_LAST_AT = "backup_last_at"  # ISO time of the last successful backup (written by the service)

    # ---- AI support ----
    AI_ENABLED = "ai_enabled"
    AI_API_KEY = "ai_api_key"  # secret; set in the bot (overrides OPENROUTER_API_KEY from .env)
    AI_MODEL = "ai_model"  # "" = AI_MODEL from .env
    AI_BASE_URL = "ai_base_url"  # "" = AI_BASE_URL from .env (OpenRouter)
    AI_DAILY_LIMIT = "ai_daily_limit"
    AI_EXTRA_PROMPT = "ai_extra_prompt"  # extra knowledge/instructions written by the admin

    # ---- KARA mobile SuperApp ----
    KARA_ENABLED = "kara_enabled"  # the mobile API is served at /api
    KARA_BRAND = "kara_brand"  # "KARA"
    KARA_BRAND_FA = "kara_brand_fa"  # "کارا"
    KARA_API_BASE = "kara_api_base"  # public base URL of the API, used in QR codes / vouchers
    KARA_SUPPORT_PHONE = "kara_support_phone"
    KARA_SUPPORT_EMAIL = "kara_support_email"
    KARA_TELEGRAM = "kara_telegram"
    KARA_INSTAGRAM = "kara_instagram"
    KARA_GOOGLE_ENABLED = "kara_google_enabled"  # show the "sign in with Google" button
    KARA_OTP_ENABLED = "kara_otp_enabled"
    KARA_OTP_LENGTH = "kara_otp_length"  # digits in the SMS code
    KARA_OTP_TTL_SECONDS = "kara_otp_ttl_seconds"
    KARA_OTP_RESEND_SECONDS = "kara_otp_resend_seconds"
    KARA_OTP_MAX_ATTEMPTS = "kara_otp_max_attempts"
    KARA_ADMIN_USERS = "kara_admin_users"  # comma-separated usernames that may sign in to the app's admin panel
    KARA_ADMIN_KEY = "kara_admin_key"  # secret: the owner key (full-ownership access)
    KARA_ADMIN_PASSWORD_HASH = "kara_admin_password_hash"  # secret: bcrypt hash of the panel password
    KARA_ADMIN_SESSION_HOURS = "kara_admin_session_hours"
    KARA_ADMIN_TRUST_DAYS = "kara_admin_trust_days"  # days a trusted device stays trusted
    KARA_ADMIN_MAX_ATTEMPTS = "kara_admin_max_attempts"  # failed logins before a temporary lock
    KARA_ADMIN_LOCK_MINUTES = "kara_admin_lock_minutes"
    KARA_CLASSIFIEDS_ENABLED = "kara_classifieds_enabled"
    KARA_CLASSIFIED_FEE = "kara_classified_fee"  # Toman to publish a listing
    KARA_CLASSIFIED_VIP_FEE = "kara_classified_vip_fee"  # Toman to mark a listing as "ویژه"
    KARA_CLASSIFIED_MIN_PHOTOS = "kara_classified_min_photos"
    KARA_STAY_ENABLED = "kara_stay_enabled"
    KARA_STAY_MIN_PHOTOS = "kara_stay_min_photos"
    KARA_STAY_SERVICE_FEE = "kara_stay_service_fee"  # percent of the total
    KARA_FEATURED_ADS = "kara_featured_ads"  # ids of the promoted listings
    KARA_SMS_PROVIDER = "kara_sms_provider"  # kavenegar | niazpak | melipayamak | smsir | console
    KARA_SMS_SENDER = "kara_sms_sender"
    KARA_SMS_API_KEY = "kara_sms_api_key"  # secret
    KARA_SMS_ENABLED = "kara_sms_enabled"
    KARA_SMS_EVENTS = "kara_sms_events"  # {event: bool} — which events send an SMS
    KARA_PUSH_ENABLED = "kara_push_enabled"
    KARA_AI_SYSTEM_PROMPT = "kara_ai_system_prompt"  # extra prompt for the in-app AI assistant
    KARA_AI_CHAT_ENABLED = "kara_ai_chat_enabled"
    KARA_WALLET_MIN = "kara_wallet_min"
    KARA_WALLET_MAX = "kara_wallet_max"
    KARA_WALLET_PRESETS = "kara_wallet_presets"
    KARA_MAINTENANCE = "kara_maintenance"  # only admins may use the app
    # The GitHub repository the app's newest build is published in. A customer who
    # forked the app points this at their own repository.
    KARA_APP_RELEASE_REPO = "kara_app_release_repo"
    KARA_APP_VERSION = "kara_app_version"
    KARA_SERVER_VERSION = "kara_server_version"


DEFAULT_WELCOME = (
    "🚀 بهترین سرویس‌های VPN، سرور مجازی و دامنه\n"
    "💰 قیمت‌های مناسب و تحویل آنی\n"
    "🔒 امنیت و پایداری بالا\n\n"
    "برای شروع از منوی زیر استفاده کنید 👇"
)

DEFAULT_CHANNEL_WELCOME = (
    "🎉 <b>به {channel} خوش اومدی!</b>\n\n"
    "✨ عضویت شما با موفقیت ثبت شد.\n"
    "🛍 سرویس‌های اختصاصی VPN، سرور مجازی و خدمات دیجیتال در <b>{shop}</b>\n\n"
    "برای مشاهده و خرید سرویس وارد ربات شو 👇"
)

DEFAULTS: dict[str, Any] = {
    K.SHOP_NAME: "SpeedVipBot",
    K.WELCOME_TEXT: DEFAULT_WELCOME,
    K.MAINTENANCE: False,
    K.BUTTON_COLOR_MODE: "native",
    K.BUTTON_THEME: {},
    K.RICH_UI_ENABLED: True,
    K.BUTTON_LOADING_ENABLED: True,
    K.BUTTON_LOADING_EMOJI: "⏳",
    K.QR_CARD_ENABLED: True,
    K.QR_BACKGROUND_FILE_ID: None,
    K.QR_BRAND_NAME: None,
    K.QR_SUBTITLE: "اسکن کنید و متصل شوید",
    K.EXPIRY_REMINDER_DAYS: [3, 1],
    K.SUPPORT_CHAT_ID: None,
    K.SUPPORT_USERNAME: None,
    K.FORCE_JOIN_ENABLED: True,
    K.FORCE_JOIN_LEAVE_MODE: "bot_and_vpn",
    K.CHANNEL_WELCOME_ENABLED: True,
    K.CHANNEL_WELCOME_TEXT: DEFAULT_CHANNEL_WELCOME,
    K.TUTORIAL_CHANNEL: None,
    K.TOPUP_MIN: 50_000,
    K.TOPUP_MAX: 10_000_000,
    K.KYC_ENABLED: True,
    K.KYC_THRESHOLD: 1_000_000,
    K.CRYPTO_MIN: 100_000,
    K.CRYPTO_MAX: 100_000_000,
    K.TOPUP_PRESETS: [50_000, 100_000, 200_000, 500_000],
    K.CARD_ENABLED: True,
    K.ZARINPAL_ENABLED: False,
    K.ZARINPAL_MERCHANT: None,
    K.ZARINPAL_SANDBOX: False,
    K.CUBEPAY_ENABLED: False,
    K.CUBEPAY_TOKEN: None,
    K.CUBEPAY_SHOW_CARD: True,
    K.NOWPAYMENTS_ENABLED: False,
    K.NOWPAYMENTS_API_KEY: None,
    K.NOWPAYMENTS_CURRENCIES: ["usdttrc20", "trx", "ton"],
    K.USD_RATE: 100_000,
    K.USD_RATE_MODE: "auto",
    K.USD_RATE_MARKUP: 0,
    K.USD_RATE_MARKET: None,
    K.USD_RATE_SOURCES: {},
    K.USD_RATE_AT: None,
    K.USD_PRICE_STEP: 1000,
    K.INVOICE_TTL_MINUTES: 60,
    K.REFERRAL_ENABLED: True,
    K.REFERRAL_PERCENT: 10,
    K.VPN_CUSTOM_ENABLED: True,
    K.VPN_PRICE_PER_GB: 3_000,
    K.VPN_PRICE_PER_DAY: 500,
    K.VPN_CUSTOM_MIN_GB: 5,
    K.VPN_CUSTOM_MAX_GB: 1000,
    K.VPN_CUSTOM_MIN_DAYS: 7,
    K.VPN_CUSTOM_MAX_DAYS: 365,
    K.VPN_CUSTOM_PANEL_ID: None,
    K.TEST_ENABLED: True,
    K.TEST_DATA_GB: 1,
    K.TEST_DAYS: 1,
    K.NOVA_TEST_PANEL_ENABLED: False,
    K.NOVA_TEST_PANEL_ID: 0,
    K.NOVA_TEST_PANEL_GB: 10,
    K.NOVA_TEST_PANEL_DAYS: 1,
    K.DL_ENABLED: True,
    K.DL_DEFAULT_QUOTA_MB: 0,
    K.DL_MAX_FILE_MB: 50,
    K.DL_PLANS: [
        {"id": 1, "title": "پکیج ۱ گیگابایت", "mb": 1024, "price": 50_000, "desc": "مناسب دانلود ویدیوها و ریلزهای یوتیوب و اینستاگرام"},
        {"id": 2, "title": "پکیج ۵ گیگابایت", "mb": 5120, "price": 200_000, "desc": "پکیج اقتصادی با ۵ گیگابایت حجم دانلود"},
    ],
    K.DL_USER_QUOTAS: {},
    K.DL_TEST_ENABLED: True,
    K.DL_TEST_MB: 100,
    K.DL_FREE_ENABLED: False,
    K.DL_FREE_COUNT: 2,
    K.DL_IG_COOKIES: "",
    K.DL_USER_HISTORY: {},
    K.VPS_OS_VERSIONS: ["22.04", "24.04", "26.04"],
    K.VPS_OS_OPTIONS: [
        {
            "token": "22.04",
            "family": "ubuntu",
            "version": "22.04",
            "label": "Ubuntu 22.04 LTS",
            "description": (
                "نسخهٔ پایدار و محبوب لینوکس اوبونتو با پشتیبانی بلندمدت (LTS) تا سال ۲۰۲۷. "
                "سازگاری گسترده با ابزارها و پنل‌های مدیریت سرور، مناسب هاست وب، دیتابیس و پروکسی."
            ),
            "enabled": True,
        },
        {
            "token": "24.04",
            "family": "ubuntu",
            "version": "24.04",
            "label": "Ubuntu 24.04 LTS",
            "description": (
                "جدیدترین نسخهٔ LTS اوبونتو با کرنل ۶.۸، پشتیبانی تا ۲۰۲۹ و بهینه‌سازی‌های جدید. "
                "گزینهٔ پیشنهادی برای نصب تازه؛ تمام سرویس‌های مدرن روی آن تست شده‌اند."
            ),
            "enabled": True,
        },
        {
            "token": "26.04",
            "family": "ubuntu",
            "version": "26.04",
            "label": "Ubuntu 26.04 LTS",
            "description": (
                "نسخهٔ جدید و در حال عرضهٔ اوبونتو. در صورت فعال بودن روی پرووایدر، "
                "آخرین امکانات کرنل و ابزارهای سیستم را خواهید داشت."
            ),
            "enabled": True,
        },
        {
            "token": "windows-2022",
            "family": "windows",
            "version": "2022",
            "label": "Windows Server 2022",
            "description": (
                "سرور ویندوز ۲۰۲۲ با رابط گرافیکی، ریموت دسکتاپ (RDP) و پشتیبانی از نرم‌افزارهای ویندوزی. "
                "مناسب میزبانی اپلیکیشن‌های دات‌نت، تریدینگ و ابزارهای گرافیکی. پیش‌فرض: زبان انگلیسی، "
                "فعال‌سازی اتوماتیک بعد از نصب."
            ),
            "enabled": True,
        },
        {
            "token": "windows-2019",
            "family": "windows",
            "version": "2019",
            "label": "Windows Server 2019",
            "description": (
                "نسخهٔ پایدار ویندوز سرور ۲۰۱۹ با پشتیبانی از RDP و نرم‌افزارهای قدیمی‌تر. "
                "مناسب زمانی که به سازگاری با سرویس‌های قدیمی ویندوزی نیاز دارید."
            ),
            "enabled": False,
        },
        {
            "token": "debian-12",
            "family": "debian",
            "version": "12",
            "label": "Debian 12 (Bookworm)",
            "description": (
                "دبیان ۱۲؛ پایه‌ای که اوبونتو روی آن ساخته شده است. سبک، سریع و بسیار پایدار. "
                "گزینهٔ خوب برای سرورهای کم‌مصرف و کسانی که می‌خواهند سیستم مینیمال داشته باشند."
            ),
            "enabled": False,
        },
    ],
    K.DOMAIN_ENABLED: True,
    K.MENU_DISABLED: [],
    K.CUSTOM_MENU_BUTTONS: [],
    K.CUSTOM_BUTTON_UNLOCKS: {},
    K.RULES_ENABLED: False,
    K.RULES_FORCE: True,
    K.RULES_TEXT: (
        "📜 <b>قوانین و مقررات استفاده از ربات</b>\n\n"
        "لطفاً پیش از استفاده از خدمات ربات، قوانین زیر را مطالعه و تایید کنید:\n\n"
        "1️⃣ استفاده غیرقانونی و خلاف مقررات از سرویس‌ها ممنوع است.\n"
        "2️⃣ مسئولیت نگهداری اطلاعات حساب و سرویس‌ها بر عهده کاربر است."
    ),
    K.RULES_BTN_TEXT: "مطالعه و تایید قوانین",
    K.RULES_BTN_COLOR: "green",
    K.RULES_BTN_EMOJI: "✅",
    K.RULES_BTN_CUSTOM_EMOJI: "",
    K.RULES_ACCEPTED_USERS: [],
    K.ADMIN_PERMISSIONS: {},
    K.DIAG_AUTO_HEAL: True,
    K.UPDATE_AUTO_INSTALL: False,
    K.UPDATE_NOTES: "",
    K.GITHUB_REPO: "",
    K.GITHUB_BRANCH: "main",
    K.GITHUB_TOKEN: "",
    K.RESELLER_INFO: (
        "💎 با خرید پنل نمایندگی، یک اکانت ادمین روی پنل اختصاصی دریافت می‌کنید و می‌توانید "
        "برای مشتریان خود کانفیگ بسازید، حجم و زمان تعیین کنید و لینک اشتراک تحویل دهید."
    ),
    K.CREATOR_IDS: [],
    K.BOT_LOCKED: False,
    K.BOT_OWNER: 0,
    K.BOT_DEMOTED: [],
    K.BOT_TRANSFER: {},
    K.SERVICE_TRANSFERS: {},
    K.BOT_LOCK_REASON: "",
    K.BOT_LICENSE_CLOCK: 0,
    K.BOT_REMOTE_LOCK: "",
    K.BOT_LICENSE_CHECK: {},
    K.BOT_VENDOR_BOT: "",
    K.BOT_LICENSE_VERIFIED_AT: 0,
    K.BOT_LICENSE_STATE: {},
    K.BOT_LICENSE_SERVERS: [],
    K.LICENSE_PUBLIC_URL: "",
    K.LICENSE_DETECTED_IP: "",
    K.LICENSE_SELLER_CONTACT: {},
    K.LICENSE_SELLER_LEARNED: {},
    K.LICENSE_PRICE: 0,
    K.LICENSE_DAYS: 0,
    K.BOT_SHOP_INFO: (
        "🤖 <b>ربات فروشگاهی SpeedVipBot</b>\n\n"
        "فروش خودکار VPN، سرور مجازی، دامنه، پنل نمایندگی و خدمات مجازی با پنل مدیریت کامل داخل تلگرام.\n"
        "بعد از خرید، کد لایسنس و دستور نصب تک‌خطی روی سرور برای شما ارسال می‌شود."
    ),
    K.VENDOR_RELAY_REQUESTS: {},
    K.RELAY_ORDERS: {},
    K.FESTIVAL_DISCOUNT: {},
    K.UPDATE_PENDING: None,
    K.BOT_SITE_ENABLED: False,
    K.BOT_SITE_VERIFIED_AT: 0,
    K.MANAGED_SITE_DOMAIN: "",
    K.MANAGED_SITE_STATE: "",
    K.MANAGED_SITE_SERVER_IP: "",
    K.SITE_LICENSE_PRICE: 0,
    K.SITE_LICENSE_INFO: (
        "<b>وب‌سایت فروشگاهی SpeedShop</b>\n\n"
        "یک فروشگاه کامل و مستقل برای همان محصولات ربات، با پرداخت، کیف پول، تیکت، پشتیبانی هوشمند و پنل مدیریت. "
        "همهٔ اطلاعات (کاربر، کیف پول، سفارش‌ها، فاکتورها، تیکت‌ها) بین ربات و سایت مشترک است.\n\n"
        "<b>راه‌اندازی (یک‌بار، خیلی ساده):</b>\n"
        "۱) ربات را به آخرین نسخه به‌روزرسانی کن (منوی مدیریت ← به‌روزرسانی).\n"
        "۲) فقط یک دستور روی سرور (برای اینکه بقیهٔ کارها از داخل ربات انجام شود):\n"
        "<code>sudo kara agent setup</code>\n"
        "۳) داخل ربات: پنل مدیریت ← «وب‌سایت 🛍» و یکی از روش‌های زیر را بزن:\n\n"
        "• <b>کلادفلر خودکار</b> (پیشنهادی، بدون باز کردن پورت): دکمهٔ «کلادفلر خودکار» ← دامنه و توکن API کلادفلر را بده؛ "
        "تونل، DNS و گواهی خودکار ساخته می‌شود.\n"
        "• <b>دامنه + گواهی</b>: دکمهٔ «تنظیم دامنه»؛ فقط باید رکورد A دامنه به سرور اشاره کند و پورت ۴۴۳ آزاد باشد.\n"
        "• <b>ساده با پورت</b>: دکمهٔ «تغییر پورت» و سپس «راه‌اندازی سایت».\n\n"
        "همه‌چیز بعد از آن از داخل ربات مدیریت می‌شود؛ نیازی به کار با ترمینال نیست."
    ),
    K.SITE_URL: "",
    K.SITE_ADMIN_CODE: "",
    K.SITE_BRAND: "",
    K.SITE_BRAND_FA: "",
    K.SITE_FONT: "vazirmatn",
    K.SITE_SECTIONS: {},
    K.SITE_ENAMAD: "",
    K.SITE_CONTACT: {},
    K.SITE_LOGO_PRESET: "",
    K.SITE_GOOGLE_CLIENT_ID: "",
    K.SITE_GOOGLE_SECRET: "",
    K.BOT_USERNAME: "",
    K.SITE_STATS: {"uptime": "99.9", "orders": 0, "users": 0, "auto": True},
    K.SITE_BOTTOM_NAV: True,
    K.SITE_ENABLED: True,
    K.MONITOR_CARD_STYLE: "intel",
    K.KEYBOARD_MODE: "inline",
    K.KEYBOARD_PERSISTENT: False,  # collapsible by default, so users can hide the keyboard and type freely
    K.COLORED_BUTTONS: True,
    K.COLOR_SCHEME: "default",
    K.PHONE_VERIFY_ENABLED: False,
    K.PHONE_VERIFY_IRAN_ONLY: False,
    K.PHONE_VERIFIED_USERS: {},
    K.TUNNEL_CONFIGS: [],
    K.TG_WALLET_ENABLED: False,
    K.TG_WALLET_ADDRESS: "",
    K.TG_WALLET_API_KEY: "",
    K.LIVE_RATES_ENABLED: True,
    K.LIVE_RATES_ITEMS: ["usd", "eur", "gbp", "aed", "try", "usdt", "gold18", "coin_emami", "coin_half", "coin_quarter"],
    K.FEEDBACK_ITEMS: [],
    K.VPN_FIRST_OFFER: {},
    K.MANAGED_HOSTING_ENABLED: False,
    K.MANAGED_CAPACITY: 0,
    K.MANAGED_IMAGE: "",
    K.BACKUP_AUTO_ENABLED: True,
    K.BACKUP_INTERVAL_HOURS: 24,
    K.BACKUP_KEEP: 10,
    K.BACKUP_SEND: True,
    K.BACKUP_CHAT_ID: None,
    K.BACKUP_LAST_AT: None,
    K.AI_ENABLED: True,
    K.AI_API_KEY: "",
    K.AI_MODEL: "",
    K.AI_BASE_URL: "",
    K.AI_DAILY_LIMIT: 30,
    K.AI_EXTRA_PROMPT: "",
    K.KARA_ENABLED: True,
    K.KARA_BRAND: "KARA",
    K.KARA_BRAND_FA: "کارا",
    K.KARA_API_BASE: "",
    K.KARA_SUPPORT_PHONE: "",
    K.KARA_SUPPORT_EMAIL: "",
    K.KARA_TELEGRAM: "",
    K.KARA_INSTAGRAM: "",
    K.KARA_GOOGLE_ENABLED: True,
    K.KARA_OTP_ENABLED: True,
    K.KARA_OTP_LENGTH: 5,
    K.KARA_OTP_TTL_SECONDS: 120,
    K.KARA_OTP_RESEND_SECONDS: 90,
    K.KARA_OTP_MAX_ATTEMPTS: 5,
    K.KARA_ADMIN_USERS: "",
    K.KARA_ADMIN_KEY: "",
    K.KARA_ADMIN_PASSWORD_HASH: "",
    K.KARA_ADMIN_SESSION_HOURS: 12,
    K.KARA_ADMIN_TRUST_DAYS: 30,
    K.KARA_ADMIN_MAX_ATTEMPTS: 8,
    K.KARA_ADMIN_LOCK_MINUTES: 15,
    K.KARA_CLASSIFIEDS_ENABLED: True,
    K.KARA_CLASSIFIED_FEE: 0,
    K.KARA_CLASSIFIED_VIP_FEE: 50_000,
    K.KARA_CLASSIFIED_MIN_PHOTOS: 10,
    K.KARA_STAY_ENABLED: True,
    K.KARA_STAY_MIN_PHOTOS: 10,
    K.KARA_STAY_SERVICE_FEE: 10,
    K.KARA_FEATURED_ADS: [],
    K.KARA_SMS_PROVIDER: "console",
    K.KARA_SMS_SENDER: "KARA",
    K.KARA_SMS_API_KEY: "",
    K.KARA_SMS_ENABLED: False,
    K.KARA_SMS_EVENTS: {
        "login": True,
        "purchase": True,
        "renewal": True,
        "payment_ok": True,
        "payment_fail": True,
        "ticket_new": True,
        "ticket_reply": True,
        "topup": True,
        "ad_new": False,
        "ad_approved": False,
        "ad_rejected": False,
        "booking": False,
    },
    K.KARA_PUSH_ENABLED: True,
    K.KARA_AI_SYSTEM_PROMPT: "",
    K.KARA_AI_CHAT_ENABLED: True,
    K.KARA_WALLET_MIN: 50_000,
    K.KARA_WALLET_MAX: 100_000_000,
    K.KARA_WALLET_PRESETS: [100_000, 500_000, 1_000_000, 5_000_000],
    K.KARA_MAINTENANCE: False,
    K.KARA_APP_RELEASE_REPO: "",
    K.KARA_APP_VERSION: "2.0.0",
    K.KARA_SERVER_VERSION: "2.0.0",
}

SECRET_KEYS = frozenset({
    K.ZARINPAL_MERCHANT,
    K.NOWPAYMENTS_API_KEY,
    K.AI_API_KEY,
    K.CUBEPAY_TOKEN,
    K.SITE_GOOGLE_SECRET,
    K.KARA_ADMIN_KEY,
    K.KARA_ADMIN_PASSWORD_HASH,
    K.KARA_SMS_API_KEY,
    K.GITHUB_TOKEN,
    K.TUNNEL_CONFIGS,
    K.TG_WALLET_API_KEY,
})


@dataclass
class _Cached:
    value: Any
    at: float


class SettingsService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], cipher: Cipher) -> None:
        import asyncio

        self._session_factory = session_factory
        self._cipher = cipher
        self._cache: dict[str, _Cached] = {}
        self._write_lock = asyncio.Lock()

    async def get(self, key: str) -> Any:
        if key not in DEFAULTS:
            raise KeyError(f"unknown setting {key!r}")
        cached = self._cache.get(key)
        if cached is not None and time.monotonic() - cached.at < CACHE_TTL:
            return cached.value
        async with self._session_factory() as session:
            row = await session.get(Setting, key)
        value = DEFAULTS[key] if row is None else self._decode(key, row.value)
        self._cache[key] = _Cached(value, time.monotonic())
        return value

    async def get_many(self, *keys: str) -> dict[str, Any]:
        now = time.monotonic()
        result: dict[str, Any] = {}
        missing: list[str] = []
        for key in keys:
            if key not in DEFAULTS:
                raise KeyError(f"unknown setting {key!r}")
            cached = self._cache.get(key)
            if cached is not None and now - cached.at < CACHE_TTL:
                result[key] = cached.value
            else:
                missing.append(key)
        if missing:
            from sqlalchemy import select as _select
            async with self._session_factory() as session:
                rows = (await session.execute(_select(Setting).where(Setting.key.in_(missing)))).scalars().all()
            by_key = {r.key: r.value for r in rows}
            t_now = time.monotonic()
            for key in missing:
                val = self._decode(key, by_key[key]) if key in by_key else DEFAULTS[key]
                self._cache[key] = _Cached(val, t_now)
                result[key] = val
        return result

    async def set(self, key: str, value: Any) -> None:
        import asyncio
        from sqlalchemy.exc import OperationalError

        if key not in DEFAULTS:
            raise KeyError(f"unknown setting {key!r}")
        stored = self._encode(key, value)
        async with self._write_lock:
            for attempt in range(6):
                try:
                    async with self._session_factory() as session:
                        stmt = upsert_insert(session, Setting).values(key=key, value=stored)
                        stmt = stmt.on_conflict_do_update(index_elements=[Setting.key], set_={"value": stmt.excluded.value})
                        await session.execute(stmt)
                        await session.commit()
                    break
                except OperationalError as exc:
                    if "database is locked" not in str(exc).lower() or attempt >= 5:
                        raise
                    await asyncio.sleep(0.12 * (attempt + 1))
        self._cache[key] = _Cached(value, time.monotonic())

    async def reset(self, key: str) -> None:
        async with self._session_factory() as session:
            row = await session.get(Setting, key)
            if row is not None:
                await session.delete(row)
                await session.commit()
        self._cache.pop(key, None)

    async def all(self) -> dict[str, Any]:
        async with self._session_factory() as session:
            rows = (await session.execute(select(Setting))).scalars().all()
        values = dict(DEFAULTS)
        values.update({row.key: self._decode(row.key, row.value) for row in rows if row.key in DEFAULTS})
        return values

    def clear_cache(self) -> None:
        self._cache.clear()

    def _encode(self, key: str, value: Any) -> Any:
        if key in SECRET_KEYS and value:
            return {"enc": self._cipher.encrypt(str(value))}
        return value

    def _decode(self, key: str, value: Any) -> Any:
        if key in SECRET_KEYS and isinstance(value, dict) and "enc" in value:
            return self._cipher.decrypt(value["enc"])
        return value
