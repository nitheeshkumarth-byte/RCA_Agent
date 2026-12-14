#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
uv sync --frozen
npm --prefix frontend ci
npm --prefix frontend run build
docker build -t rca-fixture:1 sandbox_templates/database_storage_failure
export DATABASE_URL="${DATABASE_URL:-sqlite:///rca.db}"
case "$DATABASE_URL" in postgresql*) uv run --frozen alembic upgrade head ;; esac
MODE=demo SANDBOX=docker uv run --frozen uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
