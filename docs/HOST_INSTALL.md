# نصب روی هاست/سرور بدون داکر و انتقال از سرور داکری

این راهنما برای زمانی است که می‌خواهی SpeedVipBot را **بدون داکر** روی یک سرور/هاست لینوکسی (VPS) نصب
کنی، یا یک ربات در حال اجرا روی سرور داکری را با **تمام دیتابیس** به چنین هاستی منتقل کنی.

> نکته مهم دربارهٔ «هاست اشتراکی» (cPanel): ربات تلگرام به یک پروسهٔ **دائمی** و به **PostgreSQL + Redis**
> نیاز دارد. بیشتر هاست‌های اشتراکی اجازهٔ پروسهٔ دائمی یا Postgres نمی‌دهند، پس برای این ربات مناسب
> نیستند. گزینهٔ درست، یک **VPS/سرور لینوکسی** (Ubuntu/Debian) است — حتی ارزان‌ترین پلن کافی است. این
> نصب‌کننده همان را هدف گرفته و کاملاً خودکار است.

## پیش‌نیازها

- سرور Ubuntu 22.04/24.04 یا Debian 12 با دسترسی `root` (یا `sudo`).
- توکن ربات از [@BotFather] و شناسهٔ عددی ادمین (از [@userinfobot]).
- اینترنت برای نصب بسته‌ها.

نصب‌کننده خودش این‌ها را نصب می‌کند: Python + virtualenv، PostgreSQL، Redis، و سرویس‌های systemd.

## نصب تازه (بدون داکر)

```bash
# روی سرور، به‌صورت root:
git clone https://github.com/SpeedwiT/SpeedVipBot.git /opt/speedvipbot
cd /opt/speedvipbot
sudo ./scripts/install-host.sh
```

نصب‌کننده توکن و آیدی ادمین را می‌پرسد (یا می‌توانی بدون پرسش بدهی):

```bash
sudo BOT_TOKEN=123:ABC ADMIN_IDS=111111111 ./scripts/install-host.sh --yes
```

در پایان، ربات و worker به‌صورت دو سرویس systemd اجرا می‌شوند و با ری‌استارت سرور هم خودکار بالا می‌آیند.

## مدیریت

```bash
systemctl status speedvipbot-host-bot
systemctl restart speedvipbot-host-bot speedvipbot-host-worker
journalctl -u speedvipbot-host-bot -f      # لاگ زنده
```

تنظیمات در `/opt/speedvipbot/.env` است؛ بعد از تغییر، سرویس‌ها را ری‌استارت کن.

## به‌روزرسانی

```bash
cd /opt/speedvipbot
git pull
.venv/bin/pip install -r requirements.txt
set -a && . ./.env && set +a && .venv/bin/alembic upgrade head
systemctl restart speedvipbot-host-bot speedvipbot-host-worker
```

## انتقال ربات از سرور داکری به این هاست (با کل دیتابیس)

۱) روی **سرور داکری** (جایی که الان ربات اجراست) یک بکاپ کامل بگیر:

```bash
vipbot backup
# فایل در پوشهٔ backups/ ساخته می‌شود: speedvipbot-backup-YYYYMMDD-HHMMSS.tar.gz
```

۲) فایل بکاپ را به هاست جدید کپی کن (مثلاً با `scp`):

```bash
scp backups/speedvipbot-backup-*.tar.gz root@HOST_IP:/root/
```

۳) روی **هاست جدید** نصب کن و همان لحظه دیتابیس را وارد کن:

```bash
git clone https://github.com/SpeedwiT/SpeedVipBot.git /opt/speedvipbot
cd /opt/speedvipbot
sudo ./scripts/install-host.sh --restore /root/speedvipbot-backup-*.tar.gz
```

بکاپ شامل همهٔ دیتا (کاربران، سرویس‌ها، کیف‌پول، پنل‌ها، لایسنس‌ها، تنظیمات و …) است، پس ربات دقیقاً
با همان وضعیت بالا می‌آید. توکن را همان توکن قبلی بده تا همان ربات باشد.

> اگر قبلاً نصب کرده‌ای و فقط می‌خواهی دیتا را وارد کنی:
> ```bash
> cd /opt/speedvipbot && set -a && . ./.env && set +a
> .venv/bin/python -m app.tools.backup restore /path/backup.tar.gz --yes
> systemctl restart speedvipbot-host-bot speedvipbot-host-worker
> ```

## انتقال از این هاست به جای دیگر

همین روش برعکس کار می‌کند: روی هاست `.venv/bin/python -m app.tools.backup create` بزن، فایل را ببر و روی
مقصد `--restore` کن. بکاپ‌ها بین نصب داکری و نصب هاستی **سازگار** هستند.

## رفع اشکال

- سرویس بالا نمی‌آید: `journalctl -u speedvipbot-host-bot -n 50` را ببین.
- خطای اتصال به دیتابیس: مطمئن شو `postgresql` و `redis-server` اجرا هستند
  (`systemctl status postgresql redis-server`) و مقادیر `.env` درست‌اند.
- توزیع غیر از Ubuntu/Debian: بسته‌های معادل (python3-venv، postgresql، redis) را دستی نصب کن و
  مراحل نصب‌کننده را دستی اجرا کن (venv، pip install، ساخت دیتابیس، `.env`، `alembic upgrade head`،
  و سرویس systemd).

[@BotFather]: https://t.me/BotFather
[@userinfobot]: https://t.me/userinfobot
