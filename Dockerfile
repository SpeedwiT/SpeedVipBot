FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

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
