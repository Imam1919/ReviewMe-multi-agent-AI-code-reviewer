# Stage 1: build the React dashboard
FROM node:22-slim AS dashboard
WORKDIR /dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

# Stage 2: the Python server
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first so code changes don't re-download them
COPY pyproject.toml README.md ./
COPY reviewbot ./reviewbot
RUN pip install ".[server]"

COPY alembic.ini ./
COPY migrations ./migrations
COPY --from=dashboard /dashboard/dist ./dashboard/dist

# Don't run as root
RUN useradd --create-home appuser
USER appuser

EXPOSE 8000
# Apply database migrations, then start the server on $PORT (hosts like Render set it).
# --proxy-headers: hosts terminate HTTPS in front of the container.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn reviewbot.server.api:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips '*'"]
