"""Exercise migrations, Postgres checkpoint resume, OPA, Docker and package export."""

from fastapi.testclient import TestClient

from backend.app.config import now, uid
from backend.app.main import app

with TestClient(app) as c:
    a = {
        "event_id": uid(),
        "timestamp": now(),
        "fixture": "storage",
        "severity": "critical",
        "host": "lab-db",
        "service": "payments",
        "summary": "Database write failure",
    }
    path = "/api/incidents/" + c.post("/api/incidents", json=a).json()["id"]
    state = c.get(path).json()
    assert state["status"] == "review", state.get("error", state["status"])
    assert state["policy_results"]["opa"]
    assert (
        c.post(
            path + "/review",
            json={
                "action": "approve",
                "hash": state["remediation_hash"],
                "version": 1,
                "comment": "Lab review",
            },
        ).status_code
        == 202
    )
    assert c.get(path + "/package").json()["production_verified"] is False
    print("Postgres + OPA + Docker approval passed")
    import hashlib
    import io
    import json
    import zipfile
    from pathlib import Path

    from pypdf import PdfReader

    from backend.app.database import engine

    payload = c.get(path + "/archive")
    assert payload.status_code == 200
    with zipfile.ZipFile(io.BytesIO(payload.content)) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert all(
            hashlib.sha256(z.read(k)).hexdigest() == v
            for k, v in manifest["sha256"].items()
        )
        assert manifest["plan_hash"] == manifest["sha256"]["remediation-plan.json"]
        pdf = z.read("rca-report.pdf")
        assert (
            "Probable storage exhaustion"
            in PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        )
        if __import__("os").getenv("RCA_EVAL") == "1":
            Path(".cache/report.pdf").write_bytes(pdf)
    hit = c.get("/api/knowledge", params={"q": state["incident_id"]}).json()["hits"][0]
    assert hit["evidence_references"] and hit["production_verified"] is False
    with engine.connect() as conn:
        assert conn.exec_driver_sql("select count(*) from checkpoints").scalar() > 0
    print(
        "Archive integrity, PDF, historical references and checkpoint persistence passed"
    )
