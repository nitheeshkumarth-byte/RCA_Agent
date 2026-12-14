FROM node:24-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci
COPY frontend .
RUN npm run build
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen && mkdir /data && chown 10001 /data
ENV PATH="/app/.venv/bin:$PATH"
COPY backend backend
COPY mcp_servers mcp_servers
COPY sandbox_templates sandbox_templates
COPY alembic.ini .
COPY --from=ui /ui/dist frontend/dist
USER 10001
CMD ["uvicorn","backend.app.main:app","--host","0.0.0.0"]
