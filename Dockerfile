FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# PostgreSQL 17 client (pg_restore) so the bot can read another bot's backup dump
# («import from another bot» in the admin panel). pgdg provides a client new enough for v17 dumps.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg; \
    . /etc/os-release; \
    install -d /usr/share/postgresql-common/pgdg; \
    curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc; \
    echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends postgresql-client-17 fonts-noto-color-emoji libraqm0 nodejs ffmpeg; \
    apt-get purge -y --auto-remove curl gnupg; \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./

COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN useradd --create-home --uid 1000 vipbot \
    && mkdir -p /app/data /app/backups \
    && chown -R vipbot:vipbot /app/data /app/backups \
    && chmod 755 /usr/local/bin/docker-entrypoint.sh

# The entrypoint fixes the ownership of the bind-mounted backups dir, then drops to `vipbot`.
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["python", "-m", "app.main"]
