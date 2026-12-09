"""Durable, evidence-driven incident workflow for the local proof of concept."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from knowledge import assess, retrieve
from sandbox import RETENTION

WORKER = Path(__file__).with_name("sandbox.py").resolve()
TARGET = "payments-sandbox"
RUNBOOK = {
    "id": "ARCHIVE-PAYMENTS-BACKUPS",
    "version": 1,
    "title": "Archive aged payment backups and restore retention",
    "service": "payments",
    "validation_status": "approved demonstration runbook",
    "terms": "payments database disk quota storage backup archive retention sqlite_full",
}


class WorkflowError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def invoke_local_worker(retention=None):
    command = [sys.executable, "-I", str(WORKER)]
    if retention is not None:
        command.append(str(retention))
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    with TemporaryDirectory(prefix="rca-fixture-") as directory:
        completed = subprocess.run(command, cwd=directory, env=env, capture_output=True,
                                   text=True, encoding="utf-8", timeout=12, check=True)
    return json.loads(completed.stdout)


def invoke_worker(retention=None):
    endpoint = os.environ.get("RCA_SANDBOX_URL")
    if not endpoint:
        return {**invoke_local_worker(retention), "execution_backend": "local worker"}
    data = json.dumps({"retention_days": retention}).encode()
    request = Request(endpoint, data=data, headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=15) as response:
            return {**json.loads(response.read(65_536)), "execution_backend": "sandbox container"}
    except URLError:
        raise OSError("Sandbox worker unavailable") from None


def evidence_for(alert):
    if alert["scenario"] == "missing_evidence":
        return []
    observed = invoke_worker()
    before = observed["before"]
    signals = [
        ("E1", "Storage probe", f"{before['bytes_used']} of {observed['quota_bytes']} bytes used", before["disk_percent"]),
        ("E2", "SQLite payment write", before["db_code"], before["db_write"]),
        ("E3", "Payment endpoint", f"HTTP {before['http_status']} on POST /payments", before["http_status"]),
        ("E4", "Backup inventory", "Active backup files share the simulated storage budget", observed["backups"]),
        ("E5", "Retention configuration", "Backup retention job was disabled in the fixture", observed["retention_enabled"]),
    ]
    end = datetime.fromisoformat(alert["timestamp"])
    return [{"id": key, "source": source, "summary": summary, "value": value,
             "timestamp": (end - timedelta(seconds=20 - i * 4)).isoformat()}
            for i, (key, source, summary, value) in enumerate(signals)]


def diagnose(evidence):
    signals = {item["id"]: item["value"] for item in evidence}
    if not (signals.get("E1") == 100 and signals.get("E2") is False and signals.get("E3") == 503):
        return None
    hypotheses = [
        {"branch": "Database", "hypothesis": "Storage exhaustion blocked writes", "status": "supported",
         "supports": ["E1", "E2", "E3"], "contradictions": [], "missing": []},
        {"branch": "Operational process", "hypothesis": "Disabled retention led to backup accumulation",
         "status": "supported" if signals.get("E4") and signals.get("E5") is False else "open",
         "supports": [item for item in ("E4", "E5") if item in signals], "contradictions": [], "missing": []},
    ]
    hypotheses.extend({"branch": branch, "hypothesis": hypothesis, "status": "unverified",
                       "supports": [], "contradictions": [], "missing": ["No branch-specific measurement"]}
                      for branch, hypothesis in [
                          ("Infrastructure", "Underlying storage service issue"),
                          ("Application", "Payment application regression"),
                          ("Network", "Database connection failure"),
                          ("Deployment", "Recent deployment changed behavior"),
                          ("External dependency", "Payment provider outage"),
                      ])
    whys = [
        {"answer": "The payment endpoint returned HTTP 503.", "evidence": ["E3"]},
        {"answer": "The database insert failed with a full-database error.", "evidence": ["E2"]},
        {"answer": "The active storage budget was exhausted.", "evidence": ["E1"]},
    ]
    if hypotheses[1]["status"] == "supported":
        whys.extend([
            {"answer": "Backup files occupied most of the same storage budget.", "evidence": ["E4"]},
            {"answer": "The retention job was disabled in the fixture.", "evidence": ["E5"]},
        ])
    return {"summary": "Storage exhaustion prevented the payment database from accepting writes.",
            "hypotheses": hypotheses, "whys": whys,
            "dependencies": ["Client", "Payment API", "Payment database", "Active backup storage"]}


def make_plan(incident, days, version):
    body = {
        "version": version, "target": TARGET, "runbook": RUNBOOK["id"],
        "runbook_version": RUNBOOK["version"], "retention_days": days,
        "worker_hash": hashlib.sha256(WORKER.read_bytes()).hexdigest(),
        "cause": incident["rca"]["summary"],
        "evidence_ids": sorted({key for why in incident["rca"]["whys"] for key in why["evidence"]}),
        "prerequisites": ["Verify retention policy and archive capacity.", "Capture a pre-change manifest."],
        "actions": ["Archive eligible synthetic files", "Save enabled retention configuration"],
        "expected": "Restore payment writes and free capacity while preserving retained backups.",
        "risks": ["Recovery files move location. Verify access and hashes before a real change."],
        "tests": ["Disk ≤ 80%", "SQL write", "Payment API", "Database and archive integrity", "Retention setting"],
        "rollback": ["Use the verified manifest to restore files and prior retention configuration.",
                     "Check available active storage prior to restoring files."],
    }
    return {**body, "hash": digest(body)}


def event(incident, message, **details):
    incident["timeline"].append({"timestamp": now(), "message": message, **details})


def active_run(incident):
    return incident["runs"][-1] if incident["runs"] else None


def approved_run(incident):
    approval = incident["approval"]
    run = active_run(incident)
    plan = incident["plan"]
    if incident["status"] == "approved" and approval and run and plan and run["passed"]:
        if (approval["plan_hash"] == plan["hash"] == run["plan_hash"] and approval["run_id"] == run["id"]
                and approval["plan_version"] == plan["version"] == run["version"]
                and digest({key: value for key, value in plan.items() if key != "hash"}) == plan["hash"]
                and plan["worker_hash"] == run["worker_hash"] ==
                hashlib.sha256(run["reproduction_source"].encode("utf-8")).hexdigest()):
            return run
    raise WorkflowError("An exact, tested approval is required before export.")


def new_incident(alert):
    incident = {"id": alert["id"], "alert": alert, "status": "received",
                "evidence": [], "rca": None, "retrieval": [], "plan": None, "plans": [],
                "runs": [], "approval": None, "timeline": [], "collection_attempts": 0}
    event(incident, "Alert received.")
    return incident


class Store:
    backend = "sqlite"
    vector_ranker = None

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, body TEXT NOT NULL)")

    def connection(self):
        return closing(sqlite3.connect(self.path, timeout=25))

    def list(self):
        with self.connection() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT body FROM incidents ORDER BY rowid DESC")]

    def get(self, id):
        with self.connection() as db:
            return self.read(db, id)

    def read(self, db, id):
        row = db.execute("SELECT body FROM incidents WHERE id = ?", (id,)).fetchone()
        if row is None:
            raise WorkflowError("Incident was not found.", 404)
        return json.loads(row[0])

    def create(self, alert):
        incident = new_incident(alert)
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT body FROM incidents WHERE id = ?", (incident["id"],)).fetchone()
            if previous:
                saved = json.loads(previous[0])
                if saved["alert"] != alert:
                    raise WorkflowError("Alert ID already exists with different attributes.")
                return saved, False
            db.execute("INSERT INTO incidents VALUES (?, ?)", (incident["id"], json.dumps(incident)))
        return incident, True

    def change(self, id, perform):
        with self.connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            incident = self.read(db, id)
            perform(incident)
            db.execute("UPDATE incidents SET body = ? WHERE id = ?", (json.dumps(incident), id))
            return incident

    def knowledge(self):
        records = []
        for incident in self.list():
            if incident["status"] == "approved":
                run = approved_run(incident)
                records.append({"id": incident["id"], "title": incident["rca"]["summary"],
                                "service": incident["alert"]["service"], "version": incident["plan"]["version"],
                                "retention_days": incident["plan"]["retention_days"],
                                "approved_at": incident["approval"]["timestamp"], "run_id": run["id"],
                                "validation_status": "sandbox-tested and reviewer-approved"})
        return records


def advance(incident, expected_status, history, vector_ranker=None):
    status = incident["status"]
    if status != expected_status:
        raise WorkflowError("Incident state changed. Refresh before continuing.")
    if status == "received":
        for lookback in (15, 30):
            incident["collection_attempts"] += 1
            try:
                incident["evidence"] = evidence_for(incident["alert"])
            except (subprocess.SubprocessError, OSError, ValueError):
                incident["evidence"] = []
            event(incident, f"Collected {len(incident['evidence'])} signals across a {lookback}-minute lookback.")
            if incident["evidence"]:
                incident["status"] = "collected"
                return
        incident["status"] = "escalated"
        event(incident, "Escalated after the bounded evidence collection attempts returned no signals.")
    elif status == "collected":
        incident["rca"] = diagnose(incident["evidence"])
        if incident["rca"]:
            incident["rca"]["assessment"] = assess(incident["evidence"])
        incident["status"] = "diagnosed" if incident["rca"] else "escalated"
        event(incident, "Correlated dependency evidence and ranked the hypotheses." if incident["rca"]
              else "Escalated because current evidence does not support a root cause.")
    elif status == "diagnosed":
        current_service = incident["alert"]["service"]
        incident["retrieval"], incident["retrieval_mode"] = retrieve(
            incident["evidence"], RUNBOOK, history, current_service, vector_ranker
        )
        incident["plan"] = make_plan(incident, 7, 1)
        incident["plans"].append(incident["plan"])
        incident["status"] = "planned"
        event(incident, "Retrieved service-matched guidance and proposed plan v1.")
    elif status == "planned":
        plan = incident["plan"]
        source = WORKER.read_bytes()
        if (plan["target"] != TARGET or plan["runbook"] != RUNBOOK["id"] or plan["retention_days"] not in RETENTION
                or hashlib.sha256(source).hexdigest() != plan["worker_hash"]
                or digest({k: v for k, v in plan.items() if k != "hash"}) != plan["hash"]):
            incident["status"] = "escalated"
            event(incident, "Policy blocked this plan or its recorded worker version. Incident escalated.")
            return
        event(incident, f"Policy accepted the sandbox archive runbook for v{plan['version']}.")
        try:
            result = invoke_worker(plan["retention_days"])
            if result.get("worker_hash") != plan["worker_hash"]:
                raise ValueError("Worker version differs from plan")
            result["reproduction_source"] = source.decode("utf-8")
            result["exit_code"] = 0
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            result = {"passed": False, "logs": [f"Sandbox process failed ({type(exc).__name__})."],
                      "exit_code": getattr(exc, "returncode", None)}
        run = {"id": uuid4().hex, "plan_hash": plan["hash"], "version": plan["version"],
               "timestamp": now(), **result}
        incident["runs"].append(run)
        incident["status"] = "review"
        event(incident, "Sandbox validation passed." if run["passed"] else "Sandbox validation failed.",
              run_id=run["id"], plan_version=plan["version"])
    else:
        raise WorkflowError("This incident is waiting for review or has already ended.")


def review(incident, decision, version, plan_hash, run_id, reason, days=None):
    if incident["status"] != "review":
        raise WorkflowError("This incident is not awaiting review.")
    plan = incident["plan"]
    run = active_run(incident)
    if (version, plan_hash, run_id) != (plan["version"], plan["hash"], run["id"]):
        raise WorkflowError("This decision refers to a stale plan or test run.")
    if decision == "edit":
        if type(days) is not int or days not in RETENTION or days == plan["retention_days"]:
            raise WorkflowError("Select a different allowed retention period.", 400)
        next_version = version + 1
        incident["plan"] = make_plan(incident, days, next_version)
        incident["plans"].append(incident["plan"])
        incident["approval"] = None
        incident["status"] = "planned"
        event(incident, f"Reviewer created v{next_version}. A fresh sandbox run is required.", feedback=reason)
    elif decision == "reject":
        incident["status"] = "rejected"
        event(incident, f"Reviewer rejected v{version} and escalated the incident.", feedback=reason)
    elif decision == "approve" and run["passed"] and run["plan_hash"] == plan_hash:
        incident["status"] = "approved"
        incident["approval"] = {"reviewer": "local-reviewer", "timestamp": now(), "plan_version": version,
                                "plan_hash": plan_hash, "run_id": run_id, "feedback": reason}
        event(incident, f"Reviewer approved v{version} for operations handoff.", feedback=reason)
    else:
        raise WorkflowError("Approval requires a passing test of the current plan.")
