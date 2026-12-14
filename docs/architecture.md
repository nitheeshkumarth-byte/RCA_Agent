# Architecture and decision rules

## Processing

FastAPI validates an event and inserts an incident with a unique tenant and event pair. The incident UUID is also the checkpoint thread. The gateway dispatches a Celery task with only the ID and revision or uses a local background task when BROKER_URL is absent. PostgreSQL workers use a transaction advisory lock per ID plus revision checks. Late acknowledgement permits redelivery. A queued incident is recoverable if dispatch fails.

LangGraph runs investigation, correlation, retrieval, reasoning, draft, plan, policy, sandbox and review. An interrupt stores the pending version and digest. A reviewer command resumes the saved graph. A revision change prevents a stale worker from publishing its state. Cancellation is cooperative at graph boundaries. In-flight external operations can finish. An execution ledger reserves each sandbox version. Ambiguous runs stop for manual reconciliation instead of launching a second container. A package requires matching tested bytes, a successful Docker run, seven mandatory checks and current policy permission. Only a bounded numeric page limit enters the execution container. No host path, command string, credentials or user-supplied code is passed.

## Evidence and reasoning

An in-process SDK transport connects a managed MCP session to FastMCP. Tool input is validated against discovered schemas, fixed host and service, tenant registry and bounded time window. Tools are read-only. Model choices can prioritize reads and narrow the first search. Subsequent rounds widen coverage. Each tool gets two attempts, eight seconds each and a process-local cooldown. Collection deduplicates stable evidence IDs, retains source timestamps, normalizes UTC and archives filtered payloads. Applications must supply sanitized inputs. A Grafana copy is excluded from independent evidence.

NetworkX models the service to host edge. A threshold detector identifies high utilization. A storage finding needs a recent SQLITE_FULL record and an independent Zabbix 100 percent sample no more than one minute before it. A contradictory low reading or model veto prevents the plan. There is no forced chain of five conclusions. Critique can reduce confidence but cannot approve a hypothesis without observed evidence. No narrative from a document or model executes as a command.

## Knowledge

A curator classifies documents. Only approved chunks enter retrieval. PostgreSQL uses GIN and ts_rank_cd for keyword retrieval, and HNSW with cosine distance for BGE-M3 vectors. SQLite uses in-process BM25. OpenSearch remains optional. A local ONNX or remote cross-encoder can rerank authorized results. Rank fusion sums 1/(61 + zero-based rank). Query routing handles exact IDs, single terms, runbooks and hybrid queries. One rewrite is permitted by default. Three chunks are returned and model inputs are capped in characters. Approved outcomes enter history with production_verified false. Backfill or reingest when enabling new indexes.

## Storage

Alembic revision 001 creates application tables including tenant-scoped JSON records for reports, versions, events, decisions, tests and metrics. UUID strings identify records. UTC ISO timestamps preserve chronology. The ingestion and review paths use transactions, unique keys and optimistic revisions. Some named tables are reserved for future projections. LangGraph manages its own checkpoint schema. Large evidence payloads and validation reports are stored by digest in local artifacts or S3. The workbench retains compact records and the last log lines for review. Treat the database, Redis and object store as sensitive. Tenant separation currently relies on application queries. There is no automatic retention purge.

## Failure handling

The default limits are three investigation rounds and five plan versions per incident including edits. Unsupported causes and exhausted budgets escalate. Reject closes the review. A failed infrastructure dependency records a failed state. Use recover after restoring the dependency. In PostgreSQL the recover endpoint also checks for a lost worker by attempting the same advisory lock. For an uncertain sandbox reservation, inspect the isolated runner and logs and open a new event after reconciliation. Never mark an ambiguous run passed.

