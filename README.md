# Incident Workbench

A local proof of concept for investigating a payment outage, testing remediation in a disposable sandbox, and handing the exact approved revision to operations.

## Run FastAPI with PostgreSQL and pgvector

From this directory with Docker Compose:

    docker compose up --build

Open <http://127.0.0.1:5080/>. FastAPI's interactive API documentation is at <http://127.0.0.1:5080/docs>. PostgreSQL stores incidents, reviewer decisions, and sandbox history in the `postgres-data` volume. pgvector stores document vectors and ranks reference runbooks and approved incidents by cosine distance. The default token vectors require no model download. Optional Ollama embeddings add semantic retrieval in a host-run workbench.

To run FastAPI directly with an existing PostgreSQL server, install the dependencies and set `RCA_DATABASE_URL` to that database's connection string. The database must have pgvector available. If the app role cannot create extensions, have the database owner run `CREATE EXTENSION vector` before launch.

    python -m pip install -r requirements.txt
    python app.py

With no `RCA_DATABASE_URL`, this command uses the existing SQLite demo store at `.rca/incidents.sqlite3`. To copy that history into a configured PostgreSQL database, run `python postgres_store.py .rca/incidents.sqlite3`. The import keeps the source intact and rolls back rather than overwriting conflicting incident IDs.

### Demonstrate the main workflow

1. Read the incident overview on the dashboard, then choose **Payment service outage** and trigger the alert.
2. Collect evidence, correlate the RCA, and propose remediation. Expand Fishbone branches and follow the evidence links in the 5 Whys.
3. Check policy and run the sandbox. The worker generates real backup files and a SQLite payment database in a fresh temporary directory. The fixture starts at 100% of a 1 MiB storage budget and the write probe returns SQLite's full-database error.
4. Save a revision with **14 days** of retention and run the new plan. Compare both runs and inspect the checks, file movements, and logs.
5. Approve the tested plan and download the ZIP. It contains the exact plan, evidence, audit timeline, measured test output, risk and rollback guidance, and the tested sandbox reproduction script.

Use **30 days** for a failed retest, then reject with a reason to show escalation. Use **Missing evidence** to show bounded collection retries and escalation before planning.

## Sandbox worker

Compose runs FastAPI, the PostgreSQL state store, and the sandbox worker separately. The worker has an internal network, a read-only root filesystem, temporary fixture storage, and resource limits. It uses a disposable SQLite payment fixture to reproduce the storage failure. Both execution modes accept the same fixed runbook and retention choices.

## Optional local model

Set `RCA_OLLAMA_MODEL` to the name of an installed model in an Ollama server running on loopback port 11434. This enables a structured model assessment with evidence IDs. Set `RCA_OLLAMA_EMBED_MODEL` to an installed embedding model such as `bge-m3` to add dense ranking alongside lexical retrieval. The console records the retrieval mode. Evidence correlation and plan policy use deterministic rules so the demo also runs without Ollama.

These settings apply when running the workbench directly on the host. Compose uses local token vectors by default.

## API and implementation

- `POST /investigate` accepts `id`, `host`, `service` (`payments`), `severity`, `timestamp` with timezone, and `scenario` (`payment_outage` or `missing_evidence`). Enable it by setting `RCA_WEBHOOK_TOKEN` before startup, and send the token in the `Authorization: Bearer …` header. The webhook runs the workflow through sandbox review or escalation. Identical deliveries resume existing state without repeating completed stages.
- `GET /incidents/{id}` serves the console and returns state JSON with `Accept: application/json`.
- `POST /incidents/{id}/advance` and `POST /incidents/{id}/review` update incident state transactionally. JSON calls use the browser session cookie and its `X-CSRF-Token`. A decision must match the plan version, digest, and sandbox run ID.
- `GET /incidents/{id}/package` exports the approved handoff. The package includes the exact worker source verified for that run.

The default evidence source is the measurement fixture. The webhook accepts normalized alerts. Direct monitoring MCP adapters and LangGraph orchestration are integration work. The local reviewer is the operator with access to this loopback-only server.

## Verify

    python -m unittest -v
    docker compose config --quiet

By default the local launch uses port 5080. Override with `RCA_PORT` if needed. Set `RCA_DB` for a separate state file.
