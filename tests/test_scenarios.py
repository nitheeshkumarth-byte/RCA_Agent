import asyncio
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from backend.app.collection import collect
from backend.app.config import now, uid
from backend.app.main import app


def test_dynamic_plan(monkeypatch):
    def advice(prompt, context):
        assert "fixture" not in context["alert"]
        assert "properties" in context["available"]["get_error_logs"]
        return {"tools": ["delete_host", "get_cpu_usage"], "minutes": 7}

    monkeypatch.setattr("backend.app.collection.suggest", advice)
    s = {
        "tenant_id": uid(),
        "incident_id": uid(),
        "alert_details": {
            "timestamp": now(),
            "host": "db",
            "service": "api",
            "fixture": "cpu",
            "summary": "Request delayed",
        },
        "investigation_attempts": 1,
    }
    result = asyncio.run(collect(s))
    assert result["investigation_plan"] == ["get_cpu_usage", "get_error_logs"]
    assert all(e["origin"] == "synthetic" for e in result["evidence"])


def test_concurrent_scenarios():
    with TestClient(app) as c:

        def start(f):
            body = {
                "event_id": uid(),
                "host": "db-" + f,
                "service": "payments",
                "summary": "Request delayed",
                "fixture": f,
                "severity": "high",
                "timestamp": now(),
            }
            path = "/api/incidents/" + c.post("/api/incidents", json=body).json()["id"]
            result = c.get(path).json()
            assert result["status"] == "escalated", result.get("error")
            assert result["investigation_attempts"] == 3
            assert all(e["host_id"] == body["host"] for e in result["evidence"])
            assert "package" not in result
            if f == "injection":
                assert "testsecret" not in str(result)
                assert any(
                    a.get("action") == "untrusted instruction detected"
                    for a in result["audit"]
                )
            if f == "outage":
                assert not result["evidence"] and result["evidence_errors"]
            return result["incident_id"]

        with ThreadPoolExecutor(3) as pool:
            ids = list(
                pool.map(
                    start,
                    [
                        "cpu",
                        "memory",
                        "pool",
                        "application",
                        "network",
                        "slow",
                        "dependency",
                        "injection",
                        "outage",
                    ],
                )
            )
            assert len(set(ids)) == 9
