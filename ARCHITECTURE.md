# SpeedVipBot — Architecture & Contributor Contract

Telegram store bot (aiogram 3.31, Bot API 10.3) selling **VPN configs, VPS, domains and reseller
panels**. 100% Telegram bot: no website, no FastAPI, no HTML pages, no Mini-App.

Stack: Python 3.12, aiogram 3, PostgreSQL 16 (SQLAlchemy 2 async + asyncpg, Alembic), Redis 7
(FSM storage, caches, arq job queue), Docker Compose (services: postgres, redis, migrate, bot,
worker), bash CLI `vipbot` + one-line `install.sh`.

## Hard rules (from the product owner)

1. **Language:** every text the bot shows is natural, professional **Persian**. The server CLI
   (`vipbot`, install.sh) is 100% **English**.
2. **Booleans in migrations:** `server_default=sa.text("FALSE")` / `sa.text("TRUE")`, never `"0"`/`"1"`.
   Models use `app.db.base.bool_column()`. `tests/test_migrations.py` enforces it.
3. **UI behaviour:** an inline click edits the current message in place, or replaces it with a new
   message and a brand-new keyboard. Never leave old menus/texts behind. Always render screens with
   `app.ui.screen.render(event, app, text, markup)`.
4. **Admin forms are step-by-step FSM** (one question per message, validation + re-ask on bad input,
   red cancel button on every step, final confirmation screen). No one-line `A|B|C` inputs.
5. **VipBot** (`app.core.vipbot`) is the Bot class; its `__call__` accepts `request_timeout` and
   `**kwargs`. Its outgoing middleware replaces mapped emojis with premium `<tg-emoji>` and turns a
   label's emoji into the button's custom icon.
6. **Button colors** (native Telegram button styles; optional 🟢/🔵/🔴 prefix mode):
   GREEN = actions (buy, confirm, pay, create, add), BLUE = navigation (lists, details, next, stats),
   RED = back / cancel / close / delete. Labels ≤ 32 chars, emoji at the END of the label
   (`"کیف پول 💳"`). Use `app.ui.buttons.green/blue/red` and `Kb`; never build InlineKeyboardButton by hand.
7. Main menu = V2GAF layout **without** language, "become bot reseller" and lucky-wheel buttons.
8. **Every button is themable.** Define every static button label as a `BTN_*` constant in your
   `app/texts/<feature>.py`; the admin "ظاهر دکمه‌ها" screen lists all `BTN_*` constants
   (`app.services.theme.known_buttons()`) and lets the admin change color, label and premium icon of
   each one (applied by VipBot to every outgoing keyboard, matched by the label without emojis).
   Never hard-code a static button label inline.

## Layout

```
app/
  config.py            infrastructure settings (.env)        core/context.py   App (DI container)
  core/vipbot.py       VipBot + premium emoji middleware     core/security.py  Cipher (Fernet)
  db/models/*.py       all tables (FROZEN during feature work) db/enums.py     string enums
  services/settings.py business settings (K.*, DEFAULTS)     services/wallet.py   balance + invoices
  services/purchase.py discount, checkout, referral, refund  services/notify.py   safe_send, notify_admins
  services/panels/base.py  VPN panel client contract (PanelClient, VpnUserSpec, VpnUserInfo, PanelStatus,
                       InboundInfo, AdminAccount, get_client; create_admin for automatic reseller delivery)
  services/theme.py    button theme catalogue/overrides   services/qr.py  designed QR cards
  services/expiry.py   expiry reminders for all services   utils/qrcard.py QR card renderer (Pillow)
  ui/buttons.py ui/screen.py ui/emoji.py                     utils/{text,jalali,codes}.py
  keyboards/common.py  MenuCB, AdminCB, ServiceCB, TopupCB, prefix registry
  texts/common.py      shared texts                          middlewares/base.py  throttling, db, user, force-join
  handlers/user/*.py   user routers                          handlers/admin/*.py  admin routers (IsAdmin)
  handlers/__init__.py router order                          jobs/*.py            worker jobs (arq)
  bot_setup.py main.py worker.py
tests/ conftest.py (real Postgres+Redis, mocked Telegram) tg.py (TgClient harness) factories.py
```

## Handler conventions

```python
@router.callback_query(MenuCB.filter(F.action == "wallet"))
async def wallet_home(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await render(call, app, texts.WALLET.format(balance=money(user.balance)), keyboards.wallet_home())
```

* Injected by name: `app` (App), `session` (AsyncSession, committed by middleware after the handler,
  rolled back on exception), `user` (User row; private chats), `is_admin` (bool), `bot`, `state`.
* Commit explicitly (`await session.commit()`) before calling slow external APIs (panels, gateways)
  and before notifying other people about rows they will click on.
* **Never trust callback data**: re-load objects and verify ownership (`service.user_id == user.id`)
  or admin rights in every handler. Admin routers already carry `IsAdmin()` filters.
* Escape every user/admin-provided string with `app.utils.text.esc()` inside HTML texts.
* Money is integer **Toman**; display with `money()`. Dates with `app.utils.jalali` (`jdatetime_str`,
  `jdate`), tz = `app.config.tz`. Parse numbers typed by users with `parse_int()` (Persian digits ok).
* Balance changes only via `app.services.wallet` / `app.services.purchase` (row locks + ledger).
* Purchases: `quote_price()` → `checkout()` (raises `InsufficientBalance` → show
  `texts.common.INSUFFICIENT_BALANCE` + `keyboards.common.insufficient_balance(missing, back_cb)`)
  → `create_service()` → set `invoice.service_id`. Discount input uses `texts.common.ENTER_DISCOUNT`
  / `DISCOUNT_ERRORS`. Every product details screen offers: 🟢 buy, 🔵 discount code, 🔴 back.
* Messages to other chats: `safe_send()`; admin alerts: `notify_admins()` (support group if set,
  otherwise every admin's PM).
* Subscription QR codes: `await app.services.qr.subscription_qr(app, bot, link, lines=[...])` returns
  a designed PNG card (brand title, QR, up to 4 Persian info lines, admin-uploaded background) — send
  it with `render(..., photo=png)` or `bot.send_photo(..., BufferedInputFile(png, "qr.png"))`.
* Expiry: the foundation job `app/jobs/expiry.py` reminds owners of EVERY service kind before expiry
  (`K.EXPIRY_REMINDER_DAYS`, default 3 and 1 days) and marks services EXPIRED; features must NOT send
  their own expiry reminders. After a successful renewal call `app.services.expiry.reset_reminders(service)`.
* Background work: put arq jobs in `app/jobs/<feature>.py` (`FUNCTIONS`, `CRON_JOBS`; job signature
  `async def job(ctx, ...)`, `ctx["app"]`, `ctx["bot"]`); enqueue with `await app.enqueue("job_name", ...)`.
* No catch-all handlers: every message handler is bound to an FSM state or a specific filter
  (only `handlers/fallback.py` catches leftovers).
* Callback data ≤ 64 bytes, unique prefixes (registry in `keyboards/common.py`).
* Each feature keeps its own `texts/<feature>.py`, `keyboards/<feature>.py`, `states/<feature>.py`.

## Entry points

| Main menu (`MenuCB.action`) | Owner | Admin (`AdminCB.section`) | Owner |
|---|---|---|---|
| buy, cat(arg=category id), test, renew | VPN | home, stats, users, broadcast, settings, emoji, force_join, admins | Admin shell |
| vps | VPS | payments, discounts, referral | Wallet |
| domain | Domain | panels, vpn | VPN admin |
| reseller | Reseller | vps / domains / reseller | VPS / Domain / Reseller |
| wallet (+ `TopupCB`), referral | Wallet | tickets, ai, tutorials | Support |
| tutorials, support | Support | | |
| home, account, services (list) | Foundation | theme (button colors/labels/icons, QR card) | Admin shell |
| | | backup (manual/automatic backups, restore), data (data center: all orders, global search, exports) | Backups & data (H) |

`ServiceCB(kind, id, action)` — "my services" list items; each feature handles its own `kind`
(`view`, `renew`, feature actions). `/start pay_<TXN>` is the payment-gateway return deep link (Wallet).
Every admin section screen has a red back button to `AdminCB(section="home")`.

`AdminListCB(what, id, f, page)` (prefix `al`) — the shared admin data browser, so features link to each
other's lists and cards: `users` / `user` (Admin shell), `invoices` / `invoice` / `tx` (Wallet),
`orders` / `order` (Backups & data). `id` = user filter for lists (0 = all) or the object id for cards,
`f` = owner-defined filter token, `page` = 0-based page.

## Backups

One format everywhere: `speedvipbot-backup-YYYYmmdd-HHMMSS.tar.gz` (manifest + one CSV per table, made
with PostgreSQL COPY in a single snapshot) in `config.backup_dir` (`/app/backups`, bind-mounted to
`<install dir>/backups`). Made from the bot (admin section `backup`), by the worker on the admin-set
interval (`K.BACKUP_*`), or with `python -m app.tools.backup create|list|inspect|restore|prune|auto` (used by
the `vipbot` CLI). Restores recreate the schema with Alembic at the backup's revision, load the data,
re-encrypt secrets for the current SECRET_KEY and migrate to head. While a restore runs, the Redis key
`RESTORE_FLAG_KEY` makes `DbSessionMiddleware` answer every update with `common.RESTORING`.

## Tests

Local PostgreSQL (127.0.0.1:5433) and Redis (127.0.0.1:6380) are used; Telegram is mocked:

```bash
TEST_POSTGRES_DB=vipbot_test TEST_REDIS_DB=15 .venv/bin/python -m pytest -q
```

`tests/tg.py` `TgClient`: `send()`, `send_photo()`, `click("label")`, `click_data(cb)`, `screen()`,
`texts()`, `sent(SendMessage)`, `alerts()`, `as_user(id)`; fixtures `tg` (user 5001), `admin` (1000),
`app`, `session`, `mock_session`, `queue` (FakeQueue records jobs).
