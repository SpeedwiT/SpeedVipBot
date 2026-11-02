# SpeedShop — the SpeedVipBot web storefront

SpeedShop is the website for a SpeedVipBot instance. It lives inside the bot's repository (`web/`) and
shares the **same database and Redis** as the bot, so users, wallet balances, products, orders, invoices
and tickets are identical whether a customer uses the Telegram bot or the website.

The site is **independent of the bot process**: it provisions VPN configs itself (by calling the bot's
own panel code) and keeps working even if the bot is stopped.

## What it does

- Elegant, fully animated storefront (dark/light theme, Persian/English, RTL/LTR) with **no emoji** —
  all icons are inline SVG with 3D hover micro-interactions.
- Sign in with **Google**, **Telegram** (same account as the bot) or **email + password**, with a working
  **forgot/reset password** flow.
- Shop → checkout from the **shared wallet**; VPN orders are provisioned instantly.
- Account area: services/configs, wallet, invoices, top-up (card-to-card).
- **Support**: tickets shared with the bot (the owner answers from Telegram, the user sees replies on the
  site) plus a floating **AI chat** assistant.
- **Admin**: dashboard, products, branding, top-up approvals. Reachable with a normal admin login or via a
  private `"/panel/<code>"` link (the code is set in the bot).
- **Branding**: brand name per language, Persian font picker (Vazirmatn, Estedad, Lalezar), preset animated
  logos or your own, contact links (email/Telegram), eNamad/trust badges, and section toggles.

## Licensing

The website is a paid add-on. The seller turns it on for a customer by pressing **«فعال‌سازی وب‌سایت»** on
that customer's license card in the bot. The signed license check then unlocks the site on the customer's
server within ~2 minutes. Until then the site shows a "license required" page. The seller's own bot
(vendor mode) always has the website enabled.

## Install & manage — from the server terminal

Everything is driven by the `vipbot` tool that ships with the bot:

```bash
vipbot web up                 # build & start the site (shares the bot's Postgres/Redis)
vipbot web up --tls           # also start Caddy for automatic HTTPS (SITE_DOMAIN)
vipbot web up --tunnel        # expose via a Cloudflare tunnel (no open ports, no cert)
vipbot web domain shop.example.com [you@example.com]   # use a domain with an automatic certificate
vipbot web port 8080          # change the exposed port
vipbot web tunnel <cf-token>  # configure a Cloudflare tunnel
vipbot web status             # show state and address
vipbot web down               # stop the site (the bot keeps running)
```

Automatic HTTPS (Caddy) obtains the certificate with Let's Encrypt; it tries the HTTP-01 challenge on
port 80 and automatically falls back to TLS-ALPN-01 on port 443 when port 80 is unavailable.

## Install & manage — from inside the bot

Open the bot's admin panel → **«وب‌سایت»**. After running `sudo vipbot agent setup` once on the server,
the bot can bring the site up/down, set the domain (with automatic certificate), change the port, or
configure a Cloudflare tunnel — all without touching the terminal. The seller can also set the website
license price and description there, and the admin entry code.

## Configuration

The site reads the **same `.env`** as the bot. Website-specific variables (all optional) are documented in
`.env.example` under “Website (SpeedShop)”: `WEB_PORT`, `WEB_TLS_MODE`, `SITE_URL`, `SITE_DOMAIN`,
`ACME_EMAIL`, `CF_TUNNEL_TOKEN`, `WEB_SESSION_SECRET`, `SITE_ADMINS`, `GOOGLE_CLIENT_ID/SECRET`, and the
optional SMTP settings for password-reset email (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`,
`SMTP_FROM`, `SMTP_TLS`).

## Layout

```
web/
  main.py            FastAPI app, license gate, request context
  runtime.py         builds the bot App (for independent provisioning)
  config.py          web-only settings (DB/Redis/secret come from the bot)
  core/              i18n, money, templating
  services/          auth, store, checkout, provision, support, aichat, branding, license, notify, orders
  routers/           pages, auth, account, checkout, support, admin, prefs
  templates/         Jinja templates (base, home, shop, account, support, admin, partials)
  static/            compiled Tailwind CSS, self-hosted fonts, JS (Alpine, GSAP)
  deploy/Caddyfile   automatic-HTTPS reverse proxy config
```
