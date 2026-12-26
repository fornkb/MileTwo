FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS packages
COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --compile-bytecode --python /usr/local/bin/python

FROM python:3.12-slim-bookworm
ARG APP_REVISION=unknown
# Production by default: a missing setting stops the container instead of weakening it.
ENV APP_ENV=production \
    APP_REVISION=${APP_REVISION} \
    HOST=0.0.0.0 \
    MIGRATE_ON_START=true \
    PATH=/srv/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /srv
COPY --from=packages /srv/.venv ./.venv
COPY --chmod=0755 docker/entrypoint.sh ./entrypoint.sh
COPY app ./app
COPY results/latest.json ./results/latest.json
COPY --from=web /web/dist ./web/dist
USER 10001
EXPOSE 8000
ENTRYPOINT ["/srv/entrypoint.sh"]
