# Production image: PostgreSQL-backed, migrations run via release/entry script.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt requirements-postgres.txt ./
RUN python -m pip install --no-cache-dir -r requirements-postgres.txt

COPY alembic.ini main.py ./
COPY migrations ./migrations
COPY scripts ./scripts
COPY app ./app
# Bundled content photos (farm/crop imagery referenced by templates). The disk
# mounted at /data/media shadows image files, so these ship separately and are
# synced into the volume at boot without overwriting admin uploads.
COPY media_seed ./seed-media

# Persistent uploads (product images + private lab PDFs) must live on a volume.
RUN mkdir -p /data/media
ENV MEDIA_DIR=/data/media

RUN useradd --system --home /app appuser \
    && chown -R appuser:appuser /app /data
USER appuser

EXPOSE 8000

# Boot seeds bundled content photos (new files only), runs migrations + fills
# missing business settings, then serves. This keeps free-tier hosts (no shell
# access) fully self-sufficient: seed_settings.py only fills blank keys and
# never overwrites values customised in Admin -> Settings.
# Binds $PORT so PaaS routers (Render) can reach it.
CMD ["sh", "-c", "cp -rn /app/seed-media/. /data/media/ && python -m alembic upgrade head && python scripts/seed_settings.py && python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 2 --proxy-headers"]
