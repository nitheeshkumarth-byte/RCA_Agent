import os

import pytest
from fastapi.testclient import TestClient

from backend.app.config import now, uid
from backend.app.main import app, identity, local
from backend.app.sandbox.runtime import policy


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def submit(c, fixture="storage"):
    a = {
        "host": "db-01",
        "service": "ledger",
        "event_id": uid(),
        "timestamp": now(),
        "severity": "critical",
        "summary": "Database write failed",
        "fixture": fixture,
    }
    r = c.post("/api/incidents", json=a)
    assert r.status_code == 202, r.text
    i = r.json()["id"]
    assert c.post("/api/incidents", json=a).json() == {"duplicate": True, "id": i}
    return "/api/incidents/" + i


def test_review(client):
    c = client
    path = submit(c)
    s = c.get(path).json()
    assert s["status"] == "review", s.get("error")
    assert len(s["evidence"]) == 14
    assert s["historical_context"]
    assert s["validation_results"]["tests_passed"] == 7
    s["remediation_plan"]["patch"] = "unapproved"
    assert not policy(s)["allowed"]
    d = {
        "action": "edit",
        "pages": 5,
        "version": 1,
        "hash": s["remediation_hash"],
        "comment": "Check insufficient capacity",
    }
    assert c.post(path + "/review", json=d).status_code == 202
    s = c.get(path).json()
    assert s["status"] == "review", s.get("error")
    assert s["remediation_version"] == 3
    assert s["versions"][1]["result"]["status"] == "failed"
    assert c.post(path + "/review", json=d).status_code == 409
    d = {
        "action": "approve",
        "version": 3,
        "hash": s["remediation_hash"],
        "comment": "Reviewed",
    }
    r = c.post(path + "/review", json=d)
    if os.environ["SANDBOX"] == "docker":
        assert r.status_code == 202
        assert c.get(path + "/package").json()["production_verified"] is False
    else:
        assert r.status_code == 409
        assert c.get(path + "/package").status_code == 409
        assert (
            c.post(path + "/review", json=dict(d, action="reject")).status_code == 202
        )
        assert c.get(path).json()["status"] == "rejected"


@pytest.mark.parametrize("fixture", ["missing", "conflict"])
def test_escalation(client, fixture):
    s = client.get(submit(client, fixture)).json()
    assert s["status"] == "escalated"
    assert s["investigation_attempts"] == 3
    assert "remediation_plan" not in s


def test_scope(client):
    path = submit(client, "missing")
    try:
        app.dependency_overrides[identity] = lambda: (uid(), "other", ["viewer"])
        assert client.get(path).status_code == 404
        assert client.get("/api/knowledge?q=storage").json()["hits"] == []
        app.dependency_overrides[identity] = lambda: (local, "viewer", ["viewer"])
        assert client.post(path + "/cancel").status_code == 403
    finally:
        app.dependency_overrides.clear()
