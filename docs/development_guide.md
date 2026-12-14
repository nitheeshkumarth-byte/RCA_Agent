# Development guide

Run commands at the repository root. Install Node 24, Python 3.12, uv, Docker with Linux containers and Ollama. On Windows, Docker Desktop can use WSL2. On Linux or in Ubuntu WSL2 use Linux tools and a separate environment directory. Never share a Windows virtual environment with Linux.

```sh
uv sync --frozen --extra inference
ollama pull bge-m3
npm --prefix frontend ci
npm --prefix frontend run build
docker build -t rca-fixture:1 sandbox_templates/database_storage_failure
```

The optional cross-encoder uses [Xenova/ms-marco-MiniLM-L-6-v2](https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2). Place tokenizer.json and onnx/model_quantized.onnx directly under .cache/reranker, using model_quantized.onnx as the model filename. The local test weights are already present. The following hashes identify the exact evaluated files.

|File|SHA-256|
|---|---|
|tokenizer.json|d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66|
|model_quantized.onnx|e9d8ebf845c413e981c175bfe49a3bfa9b3dcce2a3ba54875ee5df5a58639fbe|

## Windows PostgreSQL demo

Run `.\scripts\postgres-demo.ps1` in PowerShell. It starts only local PostgreSQL and OPA under the rca-local Compose project and serves the built UI on http://127.0.0.1:8010. The Windows credential file .cache/pg-demo.xml is encrypted for this Windows account. Keep it with the volume. Losing it does not reset PostgreSQL's password. Do not commit the file. The password is injected as an environment setting at runtime. The demo database is separate from any existing PostgreSQL service. Local host ports are 15439 and 18182. The demo uses rules for planning and local inference for retrieval. Only synthetic monitoring is configured.

## Linux or WSL2

Export two unique URL-safe DB_PASSWORD and MQ_PASSWORD values from a secret source, and keep them stable for the lifetime of the volumes. From WSL use /mnt/d/RCA or a separate Linux checkout. With a locally reachable Ollama server, use the following shell commands.

```sh
docker compose -p rca-local -f docker-compose.yml -f infrastructure/docker/local.yml up -d --wait postgres opa
export DATABASE_URL="postgresql+psycopg://postgres:${DB_PASSWORD}@127.0.0.1:15439/rca"
export MODE=demo SANDBOX=docker OPA_URL=http://127.0.0.1:18182
export EMBEDDING_PROVIDER=ollama EMBEDDING_MODEL=bge-m3
export RERANK_DIR=.cache/reranker
uv run --frozen --extra inference alembic upgrade head
uv run --frozen --extra inference uvicorn backend.app.main:app --host 127.0.0.1 --port 8010
```

Unset RERANK_DIR if model weights are unavailable. For a remote compatible reranker use RERANK_URL. For the offline SQLite demo only, explicitly set DATABASE_URL=sqlite:///rca.db, MODE=demo and SANDBOX=preview. No preview approvals are allowed. Original SQLite incident and checkpoint files remain independent.

## Tests

Run `uv run --frozen --extra inference pytest -q`, then repeat tests/test_workflow.py::test_review with TEST_RUNTIME=docker. Run `npm --prefix frontend test` after Playwright Chromium installation. Run `uv run --frozen --extra inference ruff check backend tests mcp_servers scripts sandbox_templates`. See [evaluation](rag_evaluation.md) for tests requiring extra PostgreSQL setup. The optional smoke and worker-crash scripts require an isolated test database, OPA, Docker, PYTHONPATH set to the repository root and RCA_EVAL=1. Run as separate processes, outside the pytest SQLite fixture.
