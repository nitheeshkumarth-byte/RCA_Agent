# Incident Workbench

A Streamlit demo for investigating a payment outage, testing a remediation in an isolated PostgreSQL sandbox, and handing the exact approved revision to operations.

## Run

    docker compose up --build

- [Streamlit dashboard](http://127.0.0.1:8501/)
- [FastAPI documentation](http://127.0.0.1:5080/docs)

PostgreSQL stores incident state, reviewer decisions, sandbox history, and pgvector embeddings in the existing `postgres-data` volume. pgvector ranks candidate runbooks and approved incidents by cosine distance. The default token vectors require no model download. Host-run FastAPI also supports optional local Ollama assessment and embeddings through `RCA_OLLAMA_MODEL` and `RCA_OLLAMA_EMBED_MODEL`.

## Demonstrate the workflow

1. Read the scenario guide on the dashboard, then choose **Payment service outage** and trigger the alert.
2. Collect evidence, correlate the RCA, and propose remediation. The **Evidence**, **Root cause**, **Corrective plan**, and **Sandbox results** tabs show each stage.
3. Run the sandbox. The worker creates a fresh PostgreSQL cluster and puts the payment relation on a dedicated 16 MiB filesystem. Synthetic backups fill that filesystem and a real database write fails with SQLSTATE `53100`. The payment probe maps the failed write to HTTP 503.
4. Save a revision with **14 days** of retention and run it. Compare the two versions and inspect the checks, archived files, and logs.
5. Approve the tested plan and download the ZIP. It contains the exact plan, evidence, timeline, measurements, rollback guidance, and the tested reproduction script.

Use **30 days** for a deliberately failing retest. Use **Missing evidence** to see bounded retries and escalation before planning.

## Runtime and API

Compose publishes Streamlit and FastAPI on loopback. PostgreSQL and the sandbox worker run on separate internal networks. Each sandbox run uses a disposable cluster, creates and checksums synthetic backup files, and checks that PostgreSQL commits payment writes after remediation. The retention setting is a tested configuration artifact. Approval creates an operations handoff.

A host-run FastAPI process requires `RCA_DATABASE_URL` pointing to PostgreSQL with pgvector and `RCA_SANDBOX_URL` pointing to the sandbox worker. Start it with `python app.py`. For Streamlit on the host, set `RCA_API_URL` and run `streamlit run workbench_ui.py`.

- `GET /incidents` lists incidents, status labels, retention options, and approved knowledge entries.
- `GET /session` issues the session cookie and CSRF token required to trigger a demo, advance an incident, or record a review. Send the token in `X-CSRF-Token` and use JSON request bodies.
- `POST /investigate` accepts normalized alerts with `id`, `host`, `service`, `severity`, `timestamp`, and `scenario`. To enable it, set `RCA_WEBHOOK_TOKEN` and send it in the bearer authorization header. Identical webhook deliveries reuse the existing incident.
- `GET /incidents/{id}/package` exports a handoff only after approval of the exact passing revision.

## Verify

    docker compose config --quiet
    docker compose run --rm --no-deps sandbox python3 sandbox.py 14

For the integration suite, set `RCA_TEST_DATABASE_URL` and `RCA_SANDBOX_URL`, then run `python -m unittest -v`. The tests create and clean up an isolated PostgreSQL schema for each integration case.
