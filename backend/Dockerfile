# NOVA backend — FastAPI + Strands agents on Amazon Bedrock.
#
# Secrets are never baked into this image. The Google OAuth client and AWS
# credentials are mounted read-only at runtime (see docker-compose.yml), so a
# built image can be pushed anywhere without carrying anything sensitive.

FROM python:3.13-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Build tooling for the awscrt wheel, removed again in the same layer so it
# never reaches the final image.
COPY requirements.txt ./
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential curl \
 && pip install --no-cache-dir -r requirements.txt \
 && apt-get purge -y --auto-remove build-essential \
 && rm -rf /var/lib/apt/lists/*

# Application code. The i18n catalogs are shared with the frontend and are read
# from disk at runtime, so they have to travel with the backend too.
COPY backend/nova ./backend/nova
COPY shared ./shared

# Run unprivileged by default. docker-compose overrides this with the host
# user's uid so that mounted files keep their original ownership and the OAuth
# client can stay mode 600.
RUN useradd --create-home --uid 10001 nova \
 && mkdir -p /app/data /app/.aws \
 && chmod -R a+rX /app \
 && chmod a+rwX /app/data
USER nova

ENV PYTHONPATH=/app/backend \
    NOVA_SQLITE_PATH=/app/data/nova.db

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["python", "-m", "uvicorn", "nova.api.app:app", \
     "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
