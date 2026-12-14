"""Measure a synthetic, isolated batch against the application API."""

import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean

root = Path(tempfile.mkdtemp())
os.environ.update(
    MODE="demo",
    SANDBOX="preview",
    DATABASE_URL="sqlite:///" + root.as_posix() + "/eval.db",
    CHECKPOINT_PATH=str(root / "state.db"),
    ARTIFACT_DIR=str(root),
    BROKER_URL="",
    MODEL_PROVIDER="rules",
    EMBEDDING_PROVIDER="off",
    RERANK_DIR="",
    RERANK_URL="",
    OPA_URL="",
    S3_BUCKET="",
    OPENSEARCH_URL="",
)
from fastapi.testclient import TestClient

from backend.app.config import now, uid
from backend.app.main import app

cases = json.loads(Path("tests/data/incidents.json").read_text())
with TestClient(app) as c:

    def investigate(case):
        start = time.perf_counter()
        a = {
            "host": "lab-" + case["scenario"],
            "service": "payments",
            "event_id": uid(),
            "summary": case["description"],
            "timestamp": now(),
            "severity": "high",
            "fixture": case["scenario"],
        }
        path = "/api/incidents/" + c.post("/api/incidents", json=a).json()["id"]
        result = c.get(path).json()
        citations = [
            x
            for h in result["hypotheses"]
            for x in h["supporting_evidence"] + h["contradicting_evidence"]
        ] + [x for w in result["five_whys_analysis"] for x in w["evidence"]]
        observations = {e["evidence_id"]: e["finding"] for e in result["evidence"]}
        return {
            "case": case["scenario"],
            "seconds": round(time.perf_counter() - start, 3),
            "outcome": result["status"],
            "correct_route": result["status"] == case["expected"],
            "assessment": result["rca_report"]["assessment"],
            "citations": len(citations),
            "valid": sum(x in observations for x in citations),
            "evidence": observations,
            "attempts": result["investigation_attempts"],
            "calls": [
                {"name": x["tool"], "ms": x["latency_ms"], "status": x["status"]}
                for x in result["tool_logs"]
            ],
        }

    start = time.perf_counter()
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(investigate, cases))
    duration = time.perf_counter() - start
    output = {
        "backend": "SQLite preview and synthetic MCP",
        "concurrency": 3,
        "elapsed": duration,
        "throughput": len(results) / duration,
        "mean_seconds": mean(x["seconds"] for x in results),
        "analytics": c.get("/api/analytics").json(),
        "cases": results,
    }
    Path("docs/incident_results.json").write_text(json.dumps(output, indent=2))
    print(output["analytics"], output["throughput"])
    assert all(x["correct_route"] and x["valid"] == x["citations"] for x in results)
