# Remaining release gates

|Priority|Gate|Evidence still needed|
|---|---|---|
|Critical|Identity, secrets and data access|Live OIDC issuer, key rotation, browser session security, enforced database roles and object policies, sanitized retention and restore tests|
|Critical|Live monitoring|Authorized read-only accounts and functioning routes for all four sources, host and datasource permission checks, field mappings, outage and latency tests|
|Critical|Sandbox|Dedicated execution service, pinned image provenance, stronger runtime qualification, orphan reconciliation, measured limits and independent security review|
|High|Investigation quality|Dynamic topology, broader validated hypotheses, causal evidence evaluation on independently labeled incidents, representative model and tool failure tests|
|High|Additional workloads|CPU, memory, pool, latency, network, dependency and configuration samples currently exercise detection and escalation. They lack full reproducible remediation experiments|
|High|Distributed operations|Transactional dispatch, queue limits, priorities, dead letters, cross-worker budgets, database failover, additional crash windows and multi-hour load|
|High|Knowledge governance|Explicit revocation, legacy ACL backfill, model version migrations, stale-index cleanup, corpus scale and multilingual relevance evaluation, audited retention|
|High|Infrastructure|Separate worker services, Kubernetes network policy, autoscaling, persistent infrastructure, external ticketing, storage lifecycle and trace export verification|
|Medium|Console|Full administration, identity and policy management, theme switching, richer graph and artifact diffs, per-node pending states and separate live/synthetic analytics|
|Medium|Evaluation|Blinded datasets, independent citation semantics, historical provenance verification, CPU, memory, queue depth, token billing and human review cost|

The system remains a development platform. A passed fixture is evidence of a specific synthetic operation. Neither production resolution nor production execution is part of this workflow.
