# راهنمای نصب و راه‌اندازی KARA روی سرور

> **کارا (KARA)** — اپلیکیشن سوپر‌اپ فارسی (RTL) بر پایه‌ی ربات `SpeedVipBot`.
> این راهنما برای یک نصب **کامل و حرفه‌ای** روی یک سرور اوبونتو (۲۲.۰۴ / ۲۴.۰۴ / ۲۶.۰۴) نوشته شده است.
> اپلیکیشن و ربات روی **یک دیتابیس و یک Redis** مشترک کار می‌کنند، پس موجودی کیف‌پول،
> سرویس‌های خریداری‌شده و صورتحساب‌ها بین تلگرام، وب‌سایت و اپلیکیشن کاملاً یکسان‌اند.

---

## فهرست

1. [پیش‌نیازها](#۱-پیش‌نیازها)
2. [نصب گام‌به‌گام (دو روش)](#۲-نصب-گام‌به‌گام)
   - [۲-۱ روش سریع: Docker Compose](#۲-۱-روش-سریع-docker-compose)
   - [۲-۲ روش دستی: systemd + Python](#۲-۲-روش-دستی-systemd--python)
3. [پیکربندی متغیرهای محیطی](#۳-پیکربندی-متغیرهای-محیطی)
4. [راه‌اندازی پنل مدیریت (اولین ورود)](#۴-راه‌اندازی-پنل-مدیریت-اولین-ورود)
5. [ساخت و انتشار اپلیکیشن اندروید](#۵-ساخت-و-انتشار-اپلیکیشن-اندروید)
6. [اتصال دامنه و HTTPS](#۶-اتصال-دامنه-و-https)
7. [درگاه‌های پرداخت](#۷-درگاه‌های-پرداخت)
8. [پیامک](#۸-پیامک)
9. [پشتیبان‌گیری](#۹-پشتیبان‌گیری)
10. [پایش و عیب‌یابی](#۱۰-پایش-و-عیب‌یابی)
11. [به‌روزرسانی](#۱۱-به‌روزرسانی)
12. [چک‌لیست نهایی](#۱۲-چک‌لیست-نهایی)

---

## ۱. پیش‌نیازها

| مورد | حداقل | پیشنهادی |
|---|---|---|
| سیستم‌عامل | Ubuntu 22.04 LTS | Ubuntu 24.04 LTS |
| CPU | ۲ هسته | ۴ هسته |
| RAM | ۲ گیگ | ۴ گیگ (اگر Redis و PostgreSQL روی همان سرورند ۸ گیگ) |
| دیسک | ۲۰ گیگ | ۴۰ گیگ |
| دامنه | — | الزامی برای HTTPS و برای اپلیکیشن اندروید (Cleartext HTTP در اندروید ۹+ مسدود است) |

نرم‌افزارهای لازم روی سرور:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y curl git ca-certificates openssl gzip ufw python3.13 python3.13-venv
```

اگر `python3.13` در مخزن اوبونتو موجود نبود (مثلاً ۲۲.۰۴):

```bash
sudo add-apt-repository ppa:deadsnakes/ppa -y
sudo apt update && sudo apt install -y python3.13 python3.13-venv
```

---

## ۲. نصب گام‌به‌گام

### ۲-۱ روش سریع: Docker Compose

این روش پیشنهادی اصلی است: PostgreSQL، Redis، ربات و وب‌سایت/API همگی با یک دستور بالا می‌آیند و
با یک دستور پایین می‌آیند.

#### گام ۱ — کد را دریافت کنید

```bash
sudo mkdir -p /opt/SpeedVipBot
sudo chown -R "$USER":"$USER" /opt/SpeedVipBot
git clone https://github.com/SpeedwiT/SpeedVipBot.git /opt/SpeedVipBot
cd /opt/SpeedVipBot
```

#### گام ۲ — Docker را نصب کنید

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker
```

#### گام ۳ — فایل `.env` را بسازید

```bash
cp .env.example .env
openssl rand -base64 48      # برای SECRET_KEY
openssl rand -base64 32      # برای POSTGRES_PASSWORD و REDIS_PASSWORD
```

مقادیر زیر **حتماً** را پر کنید (راهنمای کامل در [بخش ۳](#۳-پیکربندی-متغیرهای-محیطی)):

```bash
cat > .env <<'EOF'
BOT_TOKEN=1234567890:AAExxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
ADMIN_IDS=111111111,222222222
POSTGRES_DB=kara
POSTGRES_USER=kara
POSTGRES_PASSWORD=CHANGE_ME_RANDOM
REDIS_PASSWORD=CHANGE_ME_RANDOM
SECRET_KEY=CHANGE_ME_FERNET_KEY
TIMEZONE=Asia/Tehran
LOG_LEVEL=INFO
EOF

chmod 600 .env
```

> **`SECRET_KEY` باید یک کلید Fernet معتبر باشد.**
> آن را با این دستور بسازید (خروجی را کپی کنید):
> ```bash
> python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
> ```
> این کلید، تمام رمزهای مدیریت و اسرار مبلغین را رمزگذاری می‌کند؛ **هرگز آن را عوض نکنید** و
> **هرگز در گیت قرار ندهید**.

#### گام ۴ — بالا آوردن سرویس‌ها

```bash
docker compose up -d postgres redis
docker compose up -d
```

> سرویس `migrate` خودش پیش از بالا آمدن ربات و worker اجرا می‌شود و جدول‌ها را به‌روز
> می‌کند. برای اجرای دستیِ مهاجرت:
>
> ```bash
> docker compose run --rm migrate
> ```

مطمئن شوید سرویس‌ها بالا آمده‌اند:

```bash
docker compose ps
docker compose logs -f --tail=50 bot
```

#### گام ۵ — بالا آوردن وب‌سایت / API (لایه‌ی اپلیکیشن)

```bash
# ساده: روی پورت 8080
docker compose -f docker-compose.web.yml -f docker-compose.web.ports.yml up -d web

# یا با HTTPS خودکار (Caddy + ACME)
docker compose -f docker-compose.web.yml -f docker-compose.web.caddy80.yml \
    --profile tls up -d web caddy
```

بررسی سلامت:

```bash
curl -fsS http://127.0.0.1:8080/healthz && echo " OK"
```

#### گام ۶ — دیواره‌ی آتش

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
```

> اگر فقط از طریق SSH تونل دسترسی دارید، لازم نیست پورت‌های ۸۰/۴۴۳ را باز کنید.

---

### ۲-۲ روش دستی: systemd + Python

اگر نمی‌خواهید Docker استفاده کنید (معمولاً سریع‌تر و کم‌مصرف‌تر است):

#### گام ۱ — کد و محیط مجازی

```bash
sudo mkdir -p /opt/SpeedVipBot && cd /opt/SpeedVipBot
git clone https://github.com/SpeedwiT/SpeedVipBot.git .
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r web/requirements.txt
```

#### گام ۲ — PostgreSQL و Redis

```bash
sudo apt install -y postgresql redis-server
sudo systemctl enable --now postgresql redis-server

sudo -u postgres psql <<'SQL'
CREATE USER kara WITH PASSWORD 'CHANGE_ME_RANDOM';
CREATE DATABASE kara OWNER kara;
SQL
```

#### گام ۳ — `.env`

همان محتوای [بخش ۳](#۳-پیکربندی-متغیرهای-محیطی)، ولی این‌بار:

```bash
POSTGRES_HOST=127.0.0.1
REDIS_HOST=127.0.0.1
```

#### گام ۴ — مهاجرت دیتابیس

```bash
source .venv/bin/activate
alembic upgrade head
```

#### گام ۵ — سرویس systemd برای API/وب‌سایت

`/etc/systemd/system/kara-web.service`:

```ini
[Unit]
Description=KARA web API (FastAPI)
After=network.target postgresql.service redis-server.service
Requires=postgresql.service redis-server.service

[Service]
Type=simple
User=kara
Group=kara
WorkingDirectory=/opt/SpeedVipBot
EnvironmentFile=/opt/SpeedVipBot/.env
ExecStart=/opt/SpeedVipBot/.venv/bin/uvicorn web.main:app --host 127.0.0.1 --port 8080 --proxy-headers --forwarded-allow-ips='*'
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo useradd -r -m -d /opt/SpeedVipBot -s /usr/sbin/nologin kara
sudo chown -R kara:kara /opt/SpeedVipBot
sudo systemctl daemon-reload
sudo systemctl enable --now kara-web
sudo systemctl status kara-web
```

#### گام ۶ — Nginx به‌عنوان reverse proxy + TLS

```nginx
# /etc/nginx/sites-available/kara
server {
    listen 80;
    server_name kara.example.com;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```

```bash
sudo apt install -y nginx certbot python3-certbot-nginx
sudo ln -s /etc/nginx/sites-available/kara /etc/nginx/sites-enabled/kara
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d kara.example.com
```

> `X-Forwarded-For` برای **قفل حساب مدیر** حیاتی است: بدون آن، همه‌ی درخواست‌ها از IP سرور دیده می‌شوند.

---

## ۳. پیکربندی متغیرهای محیطی

### متغیرهای اجباری

| کلید | توضیح | نمونه |
|---|---|---|
| `BOT_TOKEN` | توکن ربات از `@BotFather` | `123456:AAE...` |
| `ADMIN_IDS` | شناسه‌های عددی مدیران (جداشده با کاما) | `111111111,222222222` |
| `POSTGRES_PASSWORD` | رمز دیتابیس | تولیدی |
| `SECRET_KEY` | کلید Fernet برای رمزگذاری اسرار | `gAAAAA...` |
| `REDIS_PASSWORD` | رمز Redis (اختیاری ولی توصیه می‌شود) | تولیدی |

### متغیرهای وب‌سایت / API

| کلید | پیش‌فرض | توضیح |
|---|---|---|
| `WEB_PORT` | `8080` | پورت داخلی اپلیکیشن وب |
| `SITE_URL` | — | آدرس عمومی سایت (در لینک‌های پیامک و QR استفاده می‌شود) |
| `SITE_DOMAIN` | — | دامنه برای Caddy/ACME |
| `ACME_EMAIL` | — | ایمیل برای گواهی TLS |
| `WEB_TLS_MODE` | `none` | `none` \| `caddy` \| `tunnel` |
| `CF_TUNNEL_TOKEN` | — | توکن Cloudflare Tunnel (برای حالت بدون پورت) |
| `WEB_SESSION_SECRET` | — | برای نشست‌های پنل وب |

### متغیرهای درگاه پرداخت

| کلید | توضیح |
|---|---|
| `ZARINPAL_MERCHANT` | کد Merchant زرین‌پال (در پنل مدیریت قابل تنظیم است) |
| `ZARINPAL_SANDBOX` | `true` برای حالت آزمایشی |
| `CUBEPAY_TOKEN` | توکن API کوبی‌پی |
| `NOWPAYMENTS_API_KEY` | کلید NowPayments |
| `CARD_ENABLED` | فعال‌سازی پرداخت کارت‌به‌کارت |

> **همه‌ی این کلیدها را می‌توانید از داخل اپلیکیشن (پنل مدیریت → تنظیمات) هم تغییر دهید**؛
> مقادیر محرمانه فقط به‌صورت رمزگذاری‌شده ذخیره می‌شوند و هرگز به‌صورت متن ساده برگردانده نمی‌شوند.

### متغیرهای هوش مصنوعی

| کلید | توضیح |
|---|---|
| `OPENROUTER_API_KEY` | کلید OpenRouter برای دستیار هوشمند |
| `AI_MODEL` | مدل پیش‌فرض، مثلاً `openrouter/auto` |

### ساخت امن کلیدها

```bash
# SECRET_KEY (Fernet)
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# رمزهای تصادفی
openssl rand -base64 32
```

---

## ۴. راه‌اندازی پنل مدیریت (اولین ورود)

پنل مدیریت اپلیکیشن با سه لایه‌ی امنیتی محافظت می‌شود:

1. **نام کاربری** — یا یک شناسه‌ی عددی تلگرام که در `ADMIN_IDS` هست، یا یک نام که در
   تنظیم `kara_admin_users` فهرست شده باشد.
2. **رمز عبور** — به‌صورت **bcrypt hash** روی سرور ذخیره می‌شود، نه متن ساده.
3. **کلید مالکیت** (`kara_admin_key`) — عامل دوم. بدون آن حتی با دانستن رمز عبور، ورود ممکن نیست.

### گام ۱ — تعیین کلید مالکیت

از داخل ربات یا با یک اسکریپت، مقدار `kara_admin_key` را تنظیم کنید. (کلید را در جای امن نگه دارید؛
اگر آن را گم کنید باید از پایگاه داده بازنشانی شود.)

### گام ۲ — تنظیم رمز عبور پنل

```bash
cd /opt/SpeedVipBot
source .venv/bin/activate
python3 - <<'PY'
import asyncio
from web.runtime import get_app
from app.services.kara import admin_auth

async def main():
    app = get_app()
    await admin_auth.set_password(app, "یک-رمز-قوی-حداقل-۸-نویسه")
    print("رمز عبور پنل مدیریت تنظیم شد.")

asyncio.run(main())
PY
```

> اگر رمز عبور از قبل تنظیم شده و می‌خواهید آن را **عوض** کنید، دستور بالا باز هم کار می‌کند؛
> فقط بلافاصله بعد از آن، نشست‌های فعال را باطل کنید (از پنل مدیریت → امنیت → تغییر رمز عبور).

### گام ۳ — افزودن مدیران

مقدار `kara_admin_users` را به فهرست شناسه‌های عددی مدیران تنظیم کنید (با کاما جدا شود).

### گام ۴ — اولین ورود در اپلیکیشن

اپلیکیشن → **پنل ادمین** → نام کاربری + رمز عبور + کلید مالکیت.

در اولین ورود می‌توانید گزینه‌ی **«این دستگاه را معتبر نگه دار»** را تیک بزنید؛
آن‌وقت تا ۳۰ روز فقط رمز عبور کافی است.

### ویژگی‌های ایمنی پنل

| قابلیت | جزئیات |
|---|---|
| قفل موقت | پس از ۸ تلاش ناموفق، حساب به مدت ۱۵ دقیقه قفل می‌شود (قابل تنظیم) |
| نشست‌های قابل ابطال | هر نشست یک ردیف در جدول `admin_sessions` دارد و از پنل قابل مشاهده است |
| تغییر رمز | با تغییر رمز، **همه‌ی نشست‌های دیگر** باطل می‌شوند |
| گزارش ممیزی | همه‌ی عملیات حساس (ورود، تغییر تنظیمات، تأیید پرداخت) ثبت می‌شود |
| اثر انگشت دستگاه | نشست به `device_id` + `user-agent` گره خورده است |

---

## ۵. ساخت و انتشار اپلیکیشن اندروید

### ۵-۱ ساخت محلی

```bash
cd /path/to/SpeediT-Vpn

# اسکلت اندروید (پروژه فقط `lib/` و `pubspec.yaml` را نگه می‌دارد)
flutter create . --org app.kara --project-name kara --platforms=android

# اعمال مانیفست، آیکون و تنظیمات Gradle کارا
bash tool/apply_overlay.sh

flutter pub get
dart run flutter_launcher_icons
flutter build apk --release --split-per-abi
```

خروجی در `build/app/outputs/flutter-apk/` ساخته می‌شود:
`app-arm64-v8a-release.apk` (اکثر گوشی‌ها)، `app-armeabi-v7a-release.apk` (قدیمی‌تر) و
`app-x86_64-release.apk` (شبیه‌ساز).

> **چرا `useLegacyPackaging = true` لازم است؟**
> `flutter_v2ray` یک فایل اجرایی بومی `tun2socks` را داخل APK می‌گذارد که باید روی دیسک
> استخراج شود. بدون این تنظیم، حالت کامل VPN (TUN) بی‌صدا شکست می‌خورد، در حالی که حالت
> proxy-only کار می‌کند. اسکریپت `tool/apply_overlay.sh` این را خودکار اضافه می‌کند.

### ۵-۲ امضای کلید رسمی (برای انتشار در کافه‌بازار)

```bash
keytool -genkey -v -keystore ~/kara-release.jks -keyalg RSA \
  -keysize 2048 -validity 10000 -alias kara
```

سپس در `android/key.properties`:

```properties
storePassword=...
keyPassword=...
keyAlias=kara
storeFile=/absolute/path/to/kara-release.jks
```

و در `android/app/build.gradle.kts`:

```kotlin
val keystoreProperties = java.util.Properties()
val keystorePropertiesFile = rootProject.file("key.properties")
if (keystorePropertiesFile.exists()) {
    keystoreProperties.load(keystorePropertiesFile.inputStream())
}
android {
    signingConfigs {
        create("release") {
            keyAlias = keystoreProperties["keyAlias"] as String
            keyPassword = keystoreProperties["keyPassword"] as String
            storeFile = file(keystoreProperties["storeFile"] as String)
            storePassword = keystoreProperties["storePassword"] as String
        }
    }
    buildTypes {
        getByName("release") { signingConfig = signingConfigs.getByName("release") }
    }
}
```

> **کلید امضا را گم نکنید.** بدون آن، نمی‌توانید نسخه‌ی به‌روزرسانی منتشر کنید
> (Android اجازه‌ی نصب نسخه‌ی جدید با امضای متفاوت را نمی‌دهد).

### ۵-۳ ساخت از طریق GitHub Actions

مخزن یک workflow آماده دارد (`.github/workflows/build.yml`) که:

1. اسکلت اندروید را می‌سازد و overlay کارا را اعمال می‌کند،
2. کلید debug ثابت را برای امضای یکسان بین همه‌ی ساخت‌ها کپی می‌کند،
3. APKها را می‌سازد و به‌عنوان artifact و release منتشر می‌کند.

برای فعال‌سازی، فقط کافی است کد را به GitHub push کنید. نام بسته `app.kara.kara` و برچسب
اپلیکیشن «کارا» خواهد بود.

### ۵-۴ اشاره به آدرس API

اپلیکیشن آدرس API را از تنظیمات سرور می‌گیرد (`kara_api_base`)، ولی می‌توانید آن را از
**تنظیمات اپلیکیشن** هم عوض کنید. حتماً از `https://` استفاده کنید — در اندروید ۹ به بعد
HTTP مسدود است.

### ۵-۵ ورود با گوگل (Google Sign-In)

ورود با گوگل **به‌صورت پیش‌فرض خاموش است**. برای فعال‌سازی، سه گام لازم است:

**گام ۱ — ساخت OAuth Client در Google Cloud Console**

1. در [console.cloud.google.com](https://console.cloud.google.com) یک پروژه بسازید (یا انتخاب کنید).
2. از منوی **APIs & Services → Credentials** یک **OAuth 2.0 Client ID** با نوع **Web application** بسازید.
3. در بخش **Authorized redirect URIs** این آدرس را اضافه کنید:

   ```
   https://your-domain.com/api/auth/google/callback
   ```

4. در همان صفحه، **Client ID** و **Client Secret** را کپی کنید.

**گام ۲ — فعال‌سازی در پنل مدیریت کارا**

از پنل مدیریت اپلیکیشن (بخش تنظیمات) این دو مقدار را ثبت کنید:

| کلید | مقدار |
|---|---|
| `kara_google_enabled` | `true` |
| `kara_google_client_id` | همان Web Client ID |
| `kara_google_client_secret` | همان Client Secret |

> **کلیدهای `kara_google_client_secret` و کلید مالکیت (`kara_admin_key`) هرگز نباید**
> در گیت commit شوند؛ هر دو در جدول `settings` به‌صورت secret ذخیره می‌شوند و از
> فایل `.env` خوانده نمی‌شوند.

**گام ۳ — کلاینت اندروید و فایل `google-services.json`**

در همان صفحه‌ی Credentials یک **OAuth client با نوع Android** بسازید:

- **Package name**: دقیقاً همان چیزی که در `android/app/build.gradle.kts` نوشته شده (به‌طور پیش‌فرض `app.kara.kara`)
- **SHA-1**: اثر انگشت کلید امضای شما (برای نسخه‌ی debug):

  ```bash
  # macOS / Linux
  keytool -list -v -keystore ~/.android/debug.keystore -alias androiddebugkey \
    -storepass android -keypass android | grep SHA1
  ```

  برای نسخه‌ی release، SHA-1 کلید `kara-release.jks` را اضافه کنید.

سپس فایل `google-services.json` را دانلود کنید و در ریشه‌ی مخزن اپلیکیشن بگذارید:

```
SpeediT-Vpn/google-services.json
```

اسکریپت `tool/apply_overlay.sh` این فایل را به‌طور خودکار در `android/app/` کپی می‌کند و
پلاگین `com.google.gms.google-services` را به `build.gradle` اضافه می‌کند. برای ساخت دستی:

```bash
cp google-services.json android/app/google-services.json
```

**گام ۴ — ساخت با `GOOGLE_SERVER_CLIENT_ID`**

اپلیکیشن برای تأیید سمت سرور به **Web Client ID** (نه Android Client ID) نیاز دارد:

```bash
flutter build apk --release \
  --dart-define=GOOGLE_SERVER_CLIENT_ID=123456789-abc.apps.googleusercontent.com \
  --dart-define=KARA_API_BASE=https://your-domain.com
```

بدون این `--dart-define`، دکمه‌ی «ورود با گوگل» با پیام
«ورود با گوگل پیکربندی نشده است» نمایش داده می‌شود و بقیه‌ی روش‌های ورود
(کد یک‌بارمصرف و گوگل) همچنان کار می‌کنند.

---

## ۶. اتصال دامنه و HTTPS

### گزینه‌ی الف — Caddy (ساده‌ترین، گواهی خودکار)

```bash
cd /opt/SpeedVipBot
# در .env:
#   SITE_DOMAIN=kara.example.com
#   ACME_EMAIL=you@example.com
docker compose -f docker-compose.web.yml -f docker-compose.web.caddy80.yml \
    --profile tls up -d web caddy
```

### گزینه‌ی ب — Cloudflare Tunnel (بدون پورت باز)

```bash
# در .env:
#   WEB_TLS_MODE=tunnel
#   CF_TUNNEL_TOKEN=<token>
docker compose -f docker-compose.web.yml -f docker-compose.web.dns.yml \
    --profile tunnel up -d web cloudflared
```

### گزینه‌ی پ — Nginx + Certbot

```bash
sudo certbot --nginx -d kara.example.com
sudo systemctl reload nginx
```

### رکورد DNS

پیش از صدور گواهی، یک رکورد `A` برای `kara.example.com` به IP سرور بسازید و
**۳۰–۶۰ ثانیه** صبر کنید تا منتشر شود.

### تست

```bash
curl -fsS https://kara.example.com/healthz && echo " OK"
```

---

## ۷. درگاه‌های پرداخت

همه‌ی درگاه‌ها از **پنل مدیریت اپلیکیشن → تنظیمات** قابل فعال‌سازی‌اند، و کلیدهای محرمانه
(merchant، توکن، API key) به‌صورت رمزگذاری‌شده ذخیره می‌شوند.

| درگاه | کلید | نکته |
|---|---|---|
| زرین‌پال | `zarinpal_merchant` | در حالت `zarinpal_sandbox=true` محیط تستی استفاده می‌شود |
| کوبی‌پی | `cubepay_token` | توکن از `@cubepy_bot` |
| کریپتو (NowPayments) | `nowpayments_api_key` | ارزها در `nowpayments_currencies` |
| کارت‌به‌کارت | — | کاربر تصویر رسید را آپلود می‌کند؛ تأیید در پنل مدیریت |

### نرخ دلار

```bash
# تنظیم دستی
settings: usd_rate = 100000

# یا خودکار (نرخ بازار + درصد markup)
settings: usd_rate_mode = "auto"
settings: usd_rate_markup = 0
```

با حالت `auto`، نرخ از بازار خوانده می‌شود و در `/api/rates` هم قابل مشاهده است.

---

## ۸. پیامک

در پنل مدیریت → تنظیمات:

- `kara_sms_enabled` — فعال‌سازی کلی
- `kara_sms_provider` — `kavenegar` | `niazpak` | `melipayamak` | `console`
- `kara_sms_sender` — شماره‌ی فرستنده
- `kara_sms_api_key` — کلید سرویس (رمزگذاری‌شده)
- `kara_sms_events` — تعیین اینکه کدام رویدادها پیامک بفرستند:
  `login`, `purchase`, `renewal`, `payment_ok`, `payment_fail`, `ticket_new`, `topup`, `ad_new`

> برای تست بدون سرویس واقعی، `kara_sms_provider=console` بگذارید — پیامک‌ها در لاگ سرور چاپ می‌شوند.

---

## ۹. پشتیبان‌گیری

پشتیبان‌گیری در دیتابیس `backups/` روی سرور ذخیره می‌شود.

```bash
# پشتیبان دستی
docker compose exec -T postgres pg_dump -U kara kara | gzip > backup-$(date +%F).sql.gz

# بازگردانی
gunzip -c backup-2026-01-01.sql.gz | docker compose exec -T postgres psql -U kara kara
```

پشتیبان‌گیری خودکار (از پنل مدیریت → پشتیبان‌گیری):

- `auto_enabled` — فعال‌سازی
- `interval_hours` — فاصله‌ی زمانی
- `keep` — چند نسخه نگه داشته شود

**پیشنهاد:** یک کرون‌جاب روزانه هم برای کپی به فضای خارج از سرور (S3، rsync به سرور دوم) بگذارید.

---

## ۱۰. پایش و عیب‌یابی

### وضعیت سرویس‌ها

```bash
docker compose ps
docker compose logs -f --tail=100 bot
docker compose logs -f --tail=100 worker
docker compose logs -f --tail=100 web
```

### سلامت سیستم

پنل مدیریت → تب **سلامت**: وضعیت API، پایگاه داده، Redis و سرورهای VPN را نشان می‌دهد.

این تب داده‌های واقعی را می‌خواند، نه مقدار ثابت:

| نشانگر | معنی |
|---|---|
| `پایگاه داده` | یک `SELECT 1` روی PostgreSQL اجرا می‌شود؛ خطای اتصال در `database_error` می‌آید |
| `Redis` | یک `PING` روی Redis اجرا می‌شود |
| `سرورها` | تعداد سرورهای ثبت‌شده در جدول `vps_servers` و وضعیت خواندن آن |

اگر دیتابیس یا Redis پاسخ ندهد، وضعیت کلی `degraded` می‌شود و تب سلامت به‌جای
«سالم» هشدار نشان می‌دهد.

```bash
# بررسی سریع از خط فرمان (بدون نیاز به ورود به پنل)
curl -fsS https://kara.example.com/healthz
```

### اعلان‌های درون‌برنامه‌ای

هر رویداد کاربر (خرید، تمدید، تأیید پرداخت، پاسخ به تیکت، تأیید آگهی، رزرو اقامت)
یک ردیف در جدول `kara_notifications` می‌سازد که در صفحه‌ی **اعلان‌ها** اپلیکیشن
(با تازه‌سازی خودکار هر ۸ ثانیه) نمایش داده می‌شود.

اگر می‌خواهید همراه هر اعلان پیامک هم ارسال شود، در پنل مدیریت → **تنظیمات پیامک**
رویدادهای دلخواه را روشن کنید. رویدادهای موجود:

```
login  purchase  renewal  payment_ok  payment_fail  topup
ticket_new  ticket_reply  ad_new  ad_approved  ad_rejected  booking
```

بررسی دستی پیامک‌های ارسال‌شده:

```bash
docker compose exec postgres psql -U postgres -d speedvipbot \
  -c "SELECT event, status, phone, sent_at FROM sms_messages ORDER BY id DESC LIMIT 20;"
```

### مشکلات رایج

| نشانه | علت | راه‌حل |
|---|---|---|
| `ModuleNotFoundError: fastapi` | وابستگی‌های وب نصب نشده | `pip install -r web/requirements.txt` |
| `RuntimeError: Form data requires "python-multipart"` | بسته‌ی multipart نصب نیست | `pip install python-multipart==0.0.20` |
| `Form data requires "python-multipart"` هنگام build image | وابستگی در `web/requirements.txt` نبود | اضافه شد — از آخرین `requirements.txt` استفاده کنید |
| کد تأیید پیامک نمی‌رسد | سرویس پیامک تنظیم نشده | `kara_sms_provider=console` را تست کنید، سپس کلید واقعی بگذارید |
| اپلیکیشن به سرور وصل نمی‌شود | آدرس API اشتباه یا بدون HTTPS | در تنظیمات اپ، آدرس را با `https://` وارد کنید |
| ورود مدیر: «هنوز حساب مدیر پیکربندی نشده» | `kara_admin_users` و `kara_admin_key` تنظیم نشده | بخش ۴ را دنبال کنید |
| VPN روی اندروید ۱۴ کار نمی‌کند | `targetSdk` بالای ۳۳ | در overlay مقدار `targetSdk = 33` تثبیت شده است |
| پرداخت تأیید نمی‌شود | callback درگاه به دامنه‌ی اشتباه می‌رود | `SITE_URL` و `kara_api_base` را اصلاح کنید |
| ۴۰۳ از پنل مدیریت | نشست منقضی شده | دوباره وارد شوید؛ مدت نشست در `kara_admin_session_hours` است |
| `Multiple head revisions are present` | تاریخچه‌ی Alembic دو شاخه دارد | `alembic heads` را بزنید؛ نسخه‌ی کارا یک head واحد دارد. در صورت خطا: `alembic upgrade heads` |
| `alembic.util.exc.CommandError` هنگام `upgrade head` | یک migration با `inspector` کار می‌کند و در حالت `--sql` شکست می‌خورد | migration را **آنلاین** اجرا کنید (بدون `--sql`)، نه در حالت آفلاین |
| ورود با گوگل: «توکن گوگل دریافت نشد» | `GOOGLE_SERVER_CLIENT_ID` هنگام ساخت داده نشده | بخش ۵-۵ را دنبال کنید و با `--dart-define` دوباره بسازید |
| `google-services.json` پیدا نشد | فایل در ریشه‌ی مخزن نیست | فایل را در `SpeediT-Vpn/google-services.json` بگذارید و `tool/apply_overlay.sh` را اجرا کنید |
| پنل مدیریت بلافاصله ۴۰۱ می‌دهد | نشست ادمین منقضی یا لغو شده | دوباره وارد شوید؛ «دستگاه مورد اعتماد» را فعال نکنید مگر برای دستگاه شخصی خودتان |

### دسترسی به لاگ ربات

```bash
docker compose logs -f bot
```

---

## ۱۱. به‌روزرسانی

### با Docker

```bash
cd /opt/SpeedVipBot
git pull
docker compose build
docker compose up -d
```

> سرویس `migrate` هنگام بالا آمدن، جدول‌ها را به‌روز می‌کند. برای اجرای دستی:
>
> ```bash
> docker compose run --rm migrate
> ```

### با systemd

```bash
cd /opt/SpeedVipBot
git pull
source .venv/bin/activate
pip install -r requirements.txt -r web/requirements.txt
alembic upgrade head
sudo systemctl restart kara-web
```

> **همیشه قبل از به‌روزرسانی پشتیبان بگیرید.** مهاجرت‌های Alembic معمولاً برگشت‌پذیرند،
> ولی پشتیبان گرفتن ارزان‌ترین بیمه است.

---

## ۱۲. چک‌لیست نهایی

قبل از انتشار، این موارد را تأیید کنید:

- [ ] `BOT_TOKEN` درست است و ربات `/start` را پاسخ می‌دهد
- [ ] `ADMIN_IDS` شامل شناسه‌ی عددی شماست
- [ ] `SECRET_KEY` یک کلید Fernet معتبر و **یکتا** است
- [ ] `kara_api_base` و `SITE_URL` آدرس `https://` صحیح دارند
- [ ] `kara_brand_fa` روی «کارا» است
- [ ] `kara_admin_users` و `kara_admin_key` تنظیم شده‌اند
- [ ] رمز عبور پنل مدیریت تنظیم شده و رمز قوی است
- [ ] اولین ورود به پنل مدیریت موفق بوده
- [ ] یک خرید آزمایشی VPN از طریق اپلیکیشن کامل شده و کانفیگ تحویل داده شده
- [ ] شارژ کیف‌پول با هر درگاه (یکی‌شان) تست شده
- [ ] یک تیکت از اپ ثبت شده و در پنل مدیریت پاسخ داده شده
- [ ] پشتیبان‌گیری خودکار فعال است و یک نسخه‌ی پشتیبان موجود است
- [ ] `/healthz` روی دامنه‌ی عمومی پاسخ ۲۰۰ می‌دهد
- [ ] APK با کلید امضای رسمی ساخته شده و کلید امضا نگه داشته می‌شود

---

## پیوست — پورت‌های مورد نیاز

| پورت | سرویس | لازم؟ |
|---|---|---|
| ۲۲ | SSH | بله |
| ۸۰ | HTTP (برای ACME و ریدایرکت) | در حالت Caddy/Nginx |
| ۴۴۳ | HTTPS | بله (مگر Cloudflare Tunnel) |
| ۵۴۳۲ | PostgreSQL | فقط اگر خارج از Docker و از راه دور |
| ۶۳۷۹ | Redis | فقط اگر خارج از Docker و از راه دور |
| ۸۰۸۰ | اپلیکیشن وب | فقط داخلی (پشت proxy) |

> **پورت‌های PostgreSQL و Redis را هرگز به اینترنت باز نکنید.**
