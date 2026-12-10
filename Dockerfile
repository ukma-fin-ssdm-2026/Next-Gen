FROM node:24-alpine AS frontend-build

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts

COPY frontend/ ./
RUN npm run build


FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    IMAGE_STORAGE_DIR=/var/lib/baraholka/uploads

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app app
RUN mkdir -p /var/lib/baraholka/uploads /app/scripts \
    && chown -R app:app /var/lib/baraholka/uploads \
    && chown root:root /app/scripts \
    && chmod 0555 /app/scripts

COPY requirements.txt requirements.lock ./
RUN python -m pip install \
    --no-cache-dir \
    --disable-pip-version-check \
    --require-hashes \
    --only-binary=:all: \
    -r requirements.lock

COPY --chown=app:app src ./src
COPY --chown=root:root --chmod=0444 scripts/seed_listings.py ./scripts/seed_listings.py
COPY --chown=root:root --chmod=0444 scripts/telegram_webhook.py ./scripts/telegram_webhook.py
COPY --chown=app:app alembic ./alembic
COPY --chown=app:app alembic.ini ./
COPY --from=frontend-build --chown=app:app /frontend/dist ./frontend/dist

USER app

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
