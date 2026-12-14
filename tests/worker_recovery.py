"""Crash only our disposable child process after a durable collection checkpoint."""

import os
import subprocess
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.config import now, uid
from backend.app.database import engine, rows
from backend.app.main import app
from backend.app.worker import process


def crash_after_collection(state):
    os._exit(73)


if __name__ == "__main__":
    if os.environ.get("RCA_EVAL") != "1" or engine.dialect.name != "postgresql":
        raise RuntimeError("Dedicated PostgreSQL test only")
    if len(sys.argv) > 1:
        with patch("backend.app.graph.correlate", crash_after_collection):
            process.run(sys.argv[1], 0)
    else:
        with TestClient(app) as c:
            with patch("backend.app.main.dispatch"):
                i = c.post(
                    "/api/incidents",
                    json={
                        "event_id": uid(),
                        "fixture": "storage",
                        "timestamp": now(),
                        "host": "lab",
                        "service": "ledger",
                        "severity": "critical",
                        "summary": "Write failure",
                    },
                ).json()["id"]
            child = subprocess.run(
                [sys.executable, __file__, i], timeout=150, check=False
            )
            assert child.returncode == 73, child.returncode
            path = "/api/incidents/" + i
            assert c.get(path).json()["status"] == "running"
            assert c.post(path + "/recover").is_success
            state = c.get(path).json()
            assert state["status"] == "review", state.get("error")
            process.run(i, 0)
            with engine.connect() as db:
                assert len(rows(db, "sandbox_executions", state["tenant_id"], i)) == 1
                assert len(rows(db, "tool_execution_logs", state["tenant_id"], i)) == 4
            assert state["investigation_attempts"] == 1
            assert c.post(path + "/cancel").is_success
            print(
                "Worker crash resumed from checkpoint. Four original tool calls, one sandbox, duplicate ignored."
            )
