# Measured performance

The local [scenario run](incident_results.json) used 12 synthetic incidents with three concurrent TestClient submissions, SQLite, rules, no networked models and preview validation. It measured 1.98 completed investigations per second, a 1.307 s mean first worker duration and 0.705 s to the only draft. There was one review and eleven escalations. This measures processing to first outcome. No service was restored. Approval and real sandbox pass rates are undefined for this preview batch. The JSON retains the last round of calls per incident. Complete call history is in tool_execution_logs during the test.

The PostgreSQL demo persisted 15 checkpoints before review, and its single handbook query took 424.26 ms including local BGE and cross-encoding. The separate Docker storage run passed seven mandatory checks. [Retrieval evaluation](rag_evaluation.md) reports all five strategies and the scale probe. A child worker was stopped at the post-collection boundary. Recovery reused four calls and created one sandbox. This test does not measure queue saturation or high availability.

No validated measurements are available for production throughput, CPU and memory consumption across a sustained workload, model cost per incident, staff time saved, or production MTTR. The process-local measurements must not be extrapolated to a cluster.
