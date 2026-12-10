# Incident Workbench

A Streamlit demo for investigating a payment outage, testing a remediation in an isolated PostgreSQL sandbox, and handing the exact approved revision to operations.

## Run

    docker compose up --build

- [Streamlit dashboard](http://127.0.0.1:8501/)
- [FastAPI documentation](http://127.0.0.1:5080/docs)

PostgreSQL stores incident state, reviewer decisions, sandbox history, and pgvector embeddings in the existing `postgres-data` volume. pgvector ranks candidate runbooks and approved incidents by cosine distance. The default token vectors require no model download. Host-run FastAPI also supports optional local Ollama assessment and embeddings through `RCA_OLLAMA_MODEL` and `RCA_OLLAMA_EMBED_MODEL`.

## Run the FastAPI process from PowerShell

With Docker Desktop running and the project virtual environment active, start the database, sandbox, and development bridge:

```powershell
docker compose -f compose.yaml -f compose.host.yaml up -d --build --wait host-bridge
$env:RCA_DATABASE_URL = 'host=127.0.0.1 port=55432 dbname=incident_workbench user=workbench'
$env:PGPASSWORD = if ($env:RCA_POSTGRES_PASSWORD) { $env:RCA_POSTGRES_PASSWORD } else { 'rca-local-demo' }
$env:RCA_SANDBOX_URL = 'http://127.0.0.1:58090/run'
python -m uvicorn app:app --reload
```

Open <http://127.0.0.1:8000/docs> or check <http://127.0.0.1:8000/health>. The optional Compose file publishes PostgreSQL and the sandbox worker to Windows loopback. If the database volume was initialized with a custom password, use that password for `PGPASSWORD`.

To run `python app.py` from the same configured shell, first stop Uvicorn, set `$env:RCA_PORT = '8000'`, and run `python app.py`.

The host-run API redirects browsers at its root URL to the [synthetic dashboard](http://127.0.0.1:8511/) by default. Set `RCA_DASHBOARD_URL` to select another dashboard.

## Demonstrate the workflow

1. Read the scenario guide on the dashboard, then choose **Payment service outage** and trigger the alert.
2. Collect evidence, correlate the RCA, and propose remediation. The **Evidence**, **Root cause**, **Corrective plan**, and **Sandbox results** tabs show each stage.
3. Run the sandbox. The worker creates a fresh PostgreSQL cluster and puts the payment relation on a dedicated 16 MiB filesystem. Synthetic backups fill that filesystem and a real database write fails with SQLSTATE `53100`. The payment probe maps the failed write to HTTP 503.
4. Save a revision with **14 days** of retention and run it. Compare the two versions and inspect the checks, archived files, and logs.
5. Approve the tested plan and download the ZIP. It contains the exact plan, evidence, timeline, measurements, rollback guidance, and the tested reproduction script.

Use **30 days** for a deliberately failing retest. Use **Missing evidence** to see bounded retries and escalation before planning.

### Additional runnable incidents

| Scenario | Evidence | Sandbox remediation |
| --- | --- | --- |
| Payment updates blocked by a database lock | A maintenance transaction blocks a payment update, which returns PostgreSQL SQLSTATE 55P03 | End the maintenance transaction and verify the payment update commits. Leaving it open demonstrates a failed review. |
| Slow payment lookup from a missing index | PostgreSQL reports a sequential scan and filters out 19,999 rows | Index the payment reference and verify the same payment is returned through an index scan. Indexing the creation timestamp demonstrates a failed review. |
| Payment writes denied by missing permissions | The payment writer’s insert fails with PostgreSQL SQLSTATE 42501 | Grant INSERT on the payment table. Check that UPDATE and DELETE stay unavailable. Granting SELECT alone demonstrates a failed review. |
| Payment deployment blocked by a missing column | The deployed payment insert fails with PostgreSQL SQLSTATE 42703 | Add the external-reference column and verify the payment saves its reference. Adding an unrelated column demonstrates a failed review. |

The reviewer can change the proposed remediation option, rerun validation, and approve the passing revision for handoff.

## Runtime and API

Compose publishes Streamlit and FastAPI on loopback. PostgreSQL and the sandbox worker run on separate internal networks. Each sandbox run uses a disposable cluster, creates and checksums synthetic backup files, and checks that PostgreSQL commits payment writes after remediation. The retention setting is a tested configuration artifact. Approval creates an operations handoff.

For Streamlit on the host, set `RCA_API_URL` to the FastAPI URL and run `streamlit run workbench_ui.py`.

- `GET /incidents` lists incidents, status labels, retention options, and approved knowledge entries.
- `GET /session` issues the session cookie and CSRF token required to trigger a demo, advance an incident, or record a review. Send the token in `X-CSRF-Token` and use JSON request bodies.
- `POST /investigate` accepts normalized alerts with `id`, `host`, `service`, `severity`, `timestamp`, and `scenario`. To enable it, set `RCA_WEBHOOK_TOKEN` and send it in the bearer authorization header. Identical webhook deliveries reuse the existing incident.
- Supported scenario IDs are `payment_outage`, `payment_lock`, `payment_lookup`, `payment_permissions`, `payment_schema`, and `missing_evidence`.
- `GET /incidents/{id}/package` exports a handoff only after approval of the exact passing revision.

## Verify

    docker compose config --quiet
    docker compose run --rm --no-deps sandbox python3 sandbox.py 14

For the integration suite, set `RCA_TEST_DATABASE_URL` and `RCA_SANDBOX_URL`, then run `python -m unittest -v`. The tests create and clean up an isolated PostgreSQL schema for each integration case.
