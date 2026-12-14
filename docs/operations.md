# Operations and integration contracts

## Local distributed demo

Create a local .env with independent random URL-safe DB_PASSWORD and MQ_PASSWORD values. The file is ignored by Git. Run `docker compose up --build --wait` and visit http://127.0.0.1:8000. Use `docker compose down` to stop services and preserve the project volumes. The topology includes the API with built UI, RabbitMQ, Celery, PostgreSQL with pgvector, OPA and Redis. The embedding cache is used only with a configured embedding service. The Compose worker uses preview mode. A host worker with the isolated runner is required for approval.

To exercise PostgreSQL plus Docker locally, start just postgres and opa with `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait postgres opa`. In a local shell export DATABASE_URL with the SQLAlchemy psycopg driver, user postgres, your local password and database rca on 127.0.0.1 port 15438. Set OPA_URL to http://127.0.0.1:18181, MODE to demo and SANDBOX to docker. Leave BROKER_URL unset. Run `uv run --extra inference alembic upgrade head`, build the fixture image, then `uv run python -m tests.postgres_smoke` against the temporary lab only. The test inserts and approves a synthetic event. The API initializes LangGraph tables during startup before the worker is admitted. Run API migrations once per release.

## HTTP surface

The supplied requirements ended at the Backend APIs heading. The following routes reflect the requested workflows. FastAPI publishes validation models at /openapi.json.

| Method and path | Purpose | Role |
| --- | --- | --- |
| GET /api/health | Database probe and runtime mode | Public |
| POST /api/webhooks/alerts or /api/incidents | Alert with event_id, host, service, timestamp with offset, summary and severity | engineer |
| GET /api/incidents | Latest 200 tenant incidents | viewer, engineer or reviewer |
| GET /api/incidents/{id} | Evidence, timeline, analyses, versions, audit and metrics | Same read roles |
| POST /api/incidents/{id}/review | action, version, hash, comment and pages for edit | reviewer |
| POST /api/incidents/{id}/cancel or /recover | Cooperative stop or redelivery | engineer |
| GET /api/incidents/{id}/package | Approved JSON only | Read roles |
| POST /api/knowledge | Curated text and metadata | curator |
| GET /api/knowledge?q= | Tenant-scoped retrieval | Read roles |
| GET /api/analytics | Tenant status counts and mean worker run time | Read roles |

Admin includes all roles within the authenticated tenant. Actions are approve, reject, investigate, retest and edit. Event IDs are idempotent within a tenant. A stale decision or untested approval returns HTTP 409.

## Monitoring

MONITORS is a JSON object keyed by provisioned tenant UUID, then by source. Set secrets through a secret manager. Only their environment variable names appear in the registry. Use dedicated read-only accounts. For example, a tenant entry may contain

```json
{
  "zabbix": {"native":true,"url":"https://monitor.invalid/api_jsonrpc.php","token_env":"ZABBIX_READ","hosts":{"db-01":{"disk_item":"32"}}},
  "graylog": {"native":true,"url":"https://logs.invalid/api/search/messages","token_env":"GRAYLOG_READ","hosts":["db-01"]},
  "pcp": {"url":"https://telemetry.invalid/cpu","token_env":"PCP_READ","hosts":["db-01"]},
  "grafana": {"url":"https://telemetry.invalid/disk","token_env":"GRAFANA_READ","hosts":["db-01"]}
}
```

Use a float utilization item expressed in percent for [Zabbix history.get](https://www.zabbix.com/documentation/current/en/manual/api/reference/history/get). The [Graylog search scripting adapter](https://go2docs.graylog.org/current/making_sense_of_your_log_data/simple_search_scripting_api.htm) expects source, service, timestamp and message columns and token authentication. Check field mappings and API versions before enabling either. The two native contracts were tested with mocked HTTP responses. For PCP and Grafana native bindings see [the MCP contracts](mcp_integration.md). Non-native routes receive a GET with host, service, start, end and tool. Return a JSON object with a records array of at most 100 objects within 64000 bytes. Each record needs an ID string, timestamp with offset, host, service, kind (cpu, disk or error) and value (percent or message). Keep raw credentials, personal information and secrets out of alerts and returned messages. Filtering is limited to common key patterns.

## Models and retrieval

The default rules provider needs no network. Set MODEL_PROVIDER to ollama or vllm, MODEL to a deployed model name, MODEL_URL to an OpenAI-compatible base including /v1 and optionally MODEL_KEY. Omit MODEL_URL to use local native Ollama with output schemas. The model must return JSON. For bedrock configure MODEL and a restricted AWS runtime role. Model configuration is server-wide. Only enable a provider approved for every tenant's data classification. The model can prioritize tools, rewrite weak searches, critique attribution and propose a page budget. Verification and policy decisions remain deterministic.

The default PostgreSQL embedding provider is Ollama bge-m3. For TEI set EMBEDDING_PROVIDER=tei and BGE_URL to a BGE-M3 service exposing /embed with a 1024-element vector per input. RERANK_URL expects /rerank with query and texts and returns index and score pairs. OPENSEARCH_URL points to a trusted service with the rca index, analyzed text and scope.keyword. Use authenticated internal proxies for these services. Configure REDIS_URL for a 15-minute tenant-keyed cache. Ingest trusted, sanitized files with `uv run python scripts/ingest_knowledge.py file.md --approved`. PDF text extraction, DOCX paragraphs, JSON, Markdown and TXT are supported. Use RCA_URL and RCA_TOKEN to target an authenticated instance. Unapproved text is excluded from search.

## Release gaps

* The Kubernetes manifest covers the API only. Provision ingress, TLS, secrets, network restrictions, storage and workers separately. In enterprise mode configure ISSUER, AUDIENCE, JWKS_URL, BROKER_URL, DATABASE_URL, OPA_URL and S3_BUCKET. Issue RS256 bearer tokens with sub, tenant_id, exp and realm_access.roles. Pre-provision matching tenant IDs. The console takes an access token in memory. Keycloak browser login and tenant administration are pending.
* Enterprise workers require an externally provisioned runsc or kata Docker runtime, a trusted Docker CLI and the prebuilt fixture. Use a dedicated isolated runner host. The supplied Compose worker has no daemon access. Never mount a Docker socket or credentials in the fixture. Verify image provenance, network boundaries, resource quotas and cleanup independently. Local Docker testing used runc. The package includes a SQLite configuration patch.
* Only one diagnosis has an end-to-end remediation fixture. Additional domain models, dependency discovery, live PCP and Grafana qualification, external ticket adapters, Ansible playbooks and other scenario-specific checks are pending. The draft ticket is internal. No production action interface exists.
* Application-level scoping, basic redaction, a first schema migration, local replay protection and append-only application events need independent review. Implement database-enforced isolation, retention, immutable audit export, stronger classification, transactional outbox delivery, failure reconciliation, capacity testing and disaster recovery before rollout. Freeze schema metadata in future migration revisions.
* Real provider credentials were unavailable. Validate live monitoring, LLM output quality, S3 encryption, OpenSearch mapping, vector relevance and authentication against dedicated test environments. Configure OTEL_EXPORTER_OTLP_ENDPOINT for FastAPI spans. Worker tracing, Langfuse, retrieval evaluations, detailed performance baselines and service-level alerting are outstanding.

