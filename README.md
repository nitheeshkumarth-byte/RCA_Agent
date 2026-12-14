# Tracewell incident workbench

Tracewell investigates infrastructure alerts, records evidence, retrieves authorized operational knowledge and routes bounded remediation experiments to review. PostgreSQL stores application records, knowledge documents, pgvector embeddings and LangGraph checkpoints. A reviewed change ends at a downloadable package. The application has no production execution endpoint.

## Open the prepared Windows workspace

From D:\RCA run `.\scripts\postgres-demo.ps1` if the service is stopped. Open [the workbench](http://127.0.0.1:8010) or [the API schema](http://127.0.0.1:8010/docs). This profile starts PostgreSQL and OPA, uses a local Docker runner, and expects Ollama with bge-m3. The optional local cross-encoder is detected under .cache/reranker. Keep the unauthenticated demo on loopback. Load synthetic data only. The original SQLite demo on port 8000 has independent data.

For a clean machine use the [Windows, WSL2 and Linux setup](docs/development_guide.md). The distributed [Compose profile](docs/deployment.md) exercises RabbitMQ and Celery with preview validation. The original scripts/setup.ps1 and scripts/setup.sh are lightweight compatibility paths. The backend default is PostgreSQL. Enterprise mode requires configured OIDC and protected service endpoints.

## Try the workflow

1. Inspect the waiting synthetic incident or choose **Storage exhaustion** and **Simulate incident**. Review the timeline, sources, current evidence, hypotheses, report versions and knowledge citations. Activity shows checkpointed workflow transitions.
2. Open **View plan**. Inspect the SQLite quota patch, risk, rollback and seven validation results. Change the page count to 5 and retest. This intentionally insufficient limit should fail. The rules provider revises the proposal in a fresh sandbox.
3. Compare versions before approval. Only an approved, Docker-validated version can be downloaded. The JSON record and ZIP include the experiment's limitations. The ZIP includes a PDF report and SHA-256 manifest. Approval never applies a production change.
4. Use **Operations** to inspect measured data, review provisioned monitoring scopes and ingest a sanitized document. Empty reader lists grant tenant-wide access to approved content. Use a nonempty list of OIDC subjects for restricted knowledge.
5. Exercise a contradictory or missing telemetry sample. The workflow escalates after bounded attempts. CPU, memory, connection, network, application and dependency examples currently support investigation and escalation. Only the storage scenario includes a validated corrective experiment.

## Verification and release status

The local implementation is **not enterprise-ready**. The [audit](docs/implementation_audit.md) separates initial findings and subsequent verification. The [release gates](docs/remaining_gaps.md) include live monitoring accounts, identity integration, additional workload experiments, infrastructure hardening and scaled failure tests.

- [Retrieval architecture](docs/rag_architecture.md) and [measured evaluation](docs/rag_evaluation.md)
- [Database migrations](docs/database_schema.md), [graph recovery](docs/langgraph_workflow.md) and [API reference](docs/api_reference.md)
- [Agent evaluation](docs/agent_evaluation.md) and [performance measurements](docs/performance_results.md)
- [Live monitoring](docs/live_monitoring_setup.md), [security](docs/security_assessment.md) and [enterprise prerequisites](docs/enterprise_deployment.md)
- [Progress record](PROGRESS.md)
