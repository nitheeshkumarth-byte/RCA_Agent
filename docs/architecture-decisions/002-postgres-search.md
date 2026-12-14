# Decision 002 • PostgreSQL as the retrieval authority

Keep existing JSON records, SQLAlchemy, pgvector and LangGraph PostgresSaver. Revision 002 adds expression indexes without destructive table rewrites. Keep the original migration unchanged. Queries check tenant and document permissions before selecting candidates. The shared investigation actor has no private reader identity. Human queries derive the subject from verified OIDC claims. An empty readers list grants tenant-wide access to approved chunks. Document keys and content digests preserve version provenance.

Use PostgreSQL English text search, ts_rank_cd and vector cosine distance. The ranks are fused with equal-weight reciprocal rank fusion. Native text scoring is distinct from BM25. An explicit BM25 mode uses rank_bm25 over the authorized corpus and should be limited to small deployments. OpenSearch is optional and can receive only tenant-wide approved chunks. It never authorizes access.

BGE-M3 via Ollama is the default for PostgreSQL. Existing TEI endpoints are still supported. Alternate models must produce 1024-dimensional vectors. A new model name requires reindexing. An inference outage leaves the sanitized text searchable. An administrator must reindex missing vectors after service recovery. SQLite remains available for explicitly configured development runs.
