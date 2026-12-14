# Workflow and restart behavior

The API validates and deduplicates alerts before dispatch. The graph in backend/app/graph.py collects, correlates, retrieves and evaluates evidence. A failed evidence check widens the time window, requests missing telemetry and escalates after three rounds. Seven categories structure the hypothesis set. A supported storage signature allows a draft and a bounded capacity plan. Other domains remain diagnostic. Policy failure or failed mandatory checks route to revision, capped at five versions including edits.

Review uses a LangGraph interrupt and a resume command. A hash and version check rejects stale input. A new decision records actor, time, incident, report version and hash, validation ID and hash and decision ID. Approval exports a package and archives knowledge. Reject ends the workflow. The recovery test in tests/worker_recovery.py exits an isolated child after its first durable collection checkpoint and then recovers through the API. The resumed graph avoids duplicate reads and duplicate sandbox execution.

The console uses a short authenticated SSE stream and periodic refresh. Workflow nodes represent observable transitions. No hidden reasoning is displayed. Collection currently calls tools serially. SSE uses a bounded polling loop on the server. Scale testing is still required.
