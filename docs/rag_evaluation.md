# Retrieval evaluation

Measured on the local Windows host with PostgreSQL 17, pgvector 1.0.0, Ollama bge-m3 (1024 dimensions), a quantized ms-marco-MiniLM-L-6-v2 cross-encoder on CPU and no OpenSearch or Redis. The corpus in [tests/data/retrieval.json](../tests/data/retrieval.json) consists of 15 authored synthetic incident reports and runbooks with 15 labeled questions. It contains no private production logs. Three additional controls cover a private document, another tenant and an unapproved draft. Labels are small-sample engineering judgments.

|Strategy|Recall@3|Precision@3|MRR|nDCG@3|Mean ms|p95 ms|
|---|---:|---:|---:|---:|---:|---:|
|PostgreSQL text|0.9333|0.3778|0.9333|0.9333|17.52|24.94|
|BGE cosine|0.8667|0.3333|0.9333|0.8818|250.58|379.60|
|RRF|0.9333|0.3778|0.9333|0.9280|195.32|242.28|
|RRF plus cross-encoder|0.9000|0.3556|0.9333|0.9075|263.71|347.39|
|Adaptive with rules evaluation|0.9667|0.3778|1.0000|0.9742|235.20|480.60|

Each strategy ran once per question. Precision divides by three even when fewer documents exist or are returned. With only one or two relevant labels per question, its maximum is low. MRR uses the first relevant result in the returned three. nDCG uses binary relevance. The adaptive path includes exact source ID routing, so its advantage includes a metadata lookup. Reranking alone reduced recall here. Do not assume it always helps. The test checks chunk text and stored evidence identifiers against the dataset. See [per-query results](retrieval_results.json) for labels, returned sources, traces, citation counts and timings. Timings include graph and model execution. Warm caches, concurrent applications and hardware load affect latency. These are not service-level objectives.

In a separate Qwen 3.5 4B smoke test the initial generic model output failed to confirm a relevant hit. After native Ollama schema enforcement, the query about waiting for a database handle returned INC-103 first. The standalone rewrite returned “debug lock wait database connection pool deadlock”. The model accepted the first result set in the new graph run (6098 ms). Model usage reported 82 input and 12 output tokens for rewriting and 130 input and 6 output tokens for evaluation. This single test establishes behavior only. The five-strategy table uses rules for relevance and does not measure Qwen accuracy.

## Index experiment

The small corpus favored ordinary tenant indexes. An independent 5,000-row synthetic probe originally found an exact sort taking 693.295 ms. The planner estimated 25 eligible embeddings instead of 5,000. Migration 003 provides model expression statistics. The revised lateral join enforces permissions before the candidate limit. The first correction selected ix_embedding_hnsw in 22.546 ms and ix_chunks_fts in 10.874 ms. The final repeat with origin filtering recorded 1.782 ms and 1.433 ms respectively. See [EXPLAIN ANALYZE plans](index_plans.json). The probe uses random 1024-dimensional vectors and a rare word, rolls back and does not measure ANN recall. These are individual plan observations, not a controlled speedup estimate.

## Reproduce

Use a disposable database and run from the repository root. Install the [inference extra and weights](development_guide.md), start Ollama, export DATABASE_URL, RCA_EVAL=1, PYTHONPATH pointing at the repository, MODE=demo, RERANK_DIR=.cache/reranker and MODEL_PROVIDER=rules. Ensure no optional remote search endpoints are configured. Apply migrations. Run `.venv/Scripts/python.exe tests/evaluate_retrieval.py` on Windows or `.venv/bin/python tests/evaluate_retrieval.py` on Linux. Run tests/index_plans.py separately for the plan experiment. Evaluation creates new tenants and writes JSON. It does not delete existing documents. Repeated runs can change ranking of tied results.

