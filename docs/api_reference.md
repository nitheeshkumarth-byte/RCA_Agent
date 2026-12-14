# API reference

Interactive schema is at /docs and machine-readable OpenAPI is at /openapi.json. Use Authorization Bearer authentication outside demo. Refer to the [route table](operations.md) for alert, review and cancellation payloads.

|Route|Permissions and behavior|
|---|---|
|GET /api/incidents/{id}/events|Tenant reader. Bounded server-sent stream of observable state changes. Reconnect or refresh after 30 seconds|
|GET /api/incidents/{id}/archive|Tenant reader. ZIP for newly approved version with PDF, patch, report JSON, manifest hashes, references, validation and decision. Older approvals retain their JSON download|
|GET /api/analytics|Tenant reader. Counts, severity, daily trends, draft and investigation timings, Docker pass rate and acceptance rate. Empty denominators return null|
|GET /api/integrations|Tenant admin. Provisioned hosts, last live call and non-secret runtime settings|
|POST /api/integrations/{source}|Tenant admin. Send enabled and hosts restricted to already provisioned bindings|
|GET /api/knowledge/documents|Reader. Approved accessible metadata plus own draft metadata|
|POST /api/knowledge|Curator. Send title, source, text, kind, approved, version, optional readers and evidence_references. The response reports chunk and embedding counts. New versions are additional records|
|POST /api/knowledge/documents/{id}/reindex|Authorized curator. Refreshes stored embeddings for a current indexed document. Legacy source reingestion may be needed|
|GET /api/knowledge?q=|Reader. Cited chunks and trace including ranking and evaluation per attempt|

The backend derives tenant and principal from identity. Never supply a tenant or reader override as query authority. A nonempty document readers list is an allowlist of subject strings, not role names. No production execution endpoint exists.
