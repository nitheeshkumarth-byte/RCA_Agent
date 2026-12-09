"""Durable, evidence-driven incident workflow for the local proof of concept."""

import hashlib
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from knowledge import assess, retrieve
from sandbox import OPTIONS, RETENTION

WORKER = Path(__file__).with_name("sandbox.py").resolve()
TARGET = "payments-sandbox"
RUNBOOK = {
    "id": "ARCHIVE-PAYMENTS-BACKUPS",
    "version": 1,
    "title": "Archive aged payment backups and restore retention",
    "service": "payments",
    "validation_status": "approved demonstration runbook",
    "terms": "payments database disk quota storage backup archive retention PostgreSQL SQLSTATE 53100",
}
SCENARIOS = {
    "payment_outage": "Payment service outage",
    "payment_lock": "Payment updates blocked by a database lock",
    "payment_lookup": "Slow payment lookup from a missing index",
    "payment_permissions": "Payment writes denied by missing permissions",
    "payment_schema": "Payment deployment blocked by a missing column",
    "missing_evidence": "Missing evidence",
}
ADDITIONAL_RUNBOOKS = {
    "payment_lock": {
        "id": "RELEASE-PAYMENT-MAINTENANCE-LOCK", "title": "Bound the maintenance transaction",
        "terms": "maintenance transaction row lock payment update timeout sqlstate 55P03",
        "cause": "An open maintenance transaction held a row lock, causing payment updates to time out.",
        "signature": {"E1": True, "E2": "55P03", "E3": 503},
        "whys": ["The payment probe returned HTTP 503.",
                 "The payment update reached the PostgreSQL lock timeout.",
                 "The maintenance transaction was still open and held the conflicting lock."],
        "prerequisites": ["Identify the blocking transaction and confirm it belongs to maintenance."],
        "expected": "Restore payment writes by releasing the conflicting maintenance lock.",
        "risks": ["Confirm all maintenance changes are ready to commit before ending the transaction."],
        "tests": ["Verify the lock is released, the payment update commits, and unrelated rows are preserved."],
        "rollback": ["Resume maintenance in a new transaction after checking invariants."],
    },
    "payment_lookup": {
        "id": "INDEX-PAYMENT-REFERENCE", "title": "Index payment reference lookups",
        "terms": "payment reference lookup missing index sequential scan query plan",
        "cause": "The payment-reference lookup scanned the table because its filter column lacked an index.",
        "whys": ["PostgreSQL used a sequential scan for the payment-reference lookup.",
                 "The query had to filter out unrelated payment rows.",
                 "The catalog contained no index on the reference column used in the filter."],
        "prerequisites": ["Confirm the slow query and the exact filter column."],
        "expected": "Use an indexed lookup while preserving payment records and query results.",
        "risks": ["An additional index consumes storage and increases write overhead."],
        "tests": ["Verify the plan uses an index and returns the same payment and table contents."],
        "rollback": ["Remove the demonstration index and verify query results are unchanged."],
    },
    "payment_permissions": {
        "id": "RESTORE-PAYMENT-INSERT-PRIVILEGE", "title": "Restore the payment writer’s INSERT privilege",
        "terms": "payment writer role missing insert grant privilege denied 42501 least privilege",
        "cause": "The payment writer role lacked INSERT on the payment table.",
        "signature": {"E1": False, "E2": "42501", "E3": 503},
        "whys": ["The payment write path returned HTTP 503.",
                 "PostgreSQL rejected the insert with insufficient privilege.",
                 "The payment writer role had no INSERT grant on the target table."],
        "prerequisites": ["Confirm the application role, target table, and required operation."],
        "expected": "Restore payment inserts with a table-level INSERT grant.",
        "risks": ["Granting privileges to the wrong role or table can expose payment data."],
        "tests": ["Verify the insert succeeds, existing rows remain intact, and UPDATE and DELETE stay unavailable."],
        "rollback": ["Revoke the INSERT grant if the change needs to be reversed."],
    },
    "payment_schema": {
        "id": "ADD-PAYMENT-EXTERNAL-REFERENCE", "title": "Align the database with the deployed payment query",
        "terms": "payment failed deployment schema migration external reference missing column 42703",
        "cause": "The deployed payment query referenced a column missing from the database schema.",
        "signature": {"E1": False, "E2": "42703", "E3": 503},
        "whys": ["The deployed payment write path returned HTTP 503.",
                 "PostgreSQL rejected the insert because the query referenced an undefined column.",
                 "The schema was missing the external_reference column expected by the deployed query."],
        "prerequisites": ["Check the deployed query, expected column type, and compatibility with existing rows."],
        "expected": "Restore payment writes and persist the external reference without modifying existing payments.",
        "risks": ["Schema changes can lock the target table. Coordinate rollout and application compatibility."],
        "tests": ["Verify the migration adds the required column, the reference is stored, and existing rows remain intact."],
        "rollback": ["Roll back the application before removing its required column. Preserve references already stored."],
    },
}


def runbook_for(scenario):
    if scenario == "payment_outage":
        return RUNBOOK
    spec = ADDITIONAL_RUNBOOKS[scenario]
    return {**{key: spec[key] for key in ("id", "title", "terms")}, "version": 1, "service": "payments",
            "validation_status": "approved demonstration runbook"}


class WorkflowError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def invoke_worker(option=None, *, scenario="payment_outage"):
    endpoint = os.environ.get("RCA_SANDBOX_URL")
    if not endpoint:
        raise OSError("The PostgreSQL sandbox endpoint is not configured.")
    data = json.dumps({"scenario": scenario, "option": option}).encode()
    request = Request(endpoint, data=data, headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=40) as response:
            return {**json.loads(response.read(65_536)), "execution_backend": "PostgreSQL sandbox container"}
    except URLError:
        raise OSError("Sandbox worker unavailable") from None


def evidence_for(alert):
    scenario = alert["scenario"]
    if scenario == "missing_evidence":
        return []
    observed = invoke_worker(scenario=scenario)
    signals = observed.get("signals")
    if signals is None:
        signals = storage_signals(observed)
    end = datetime.fromisoformat(alert["timestamp"])
    return [{"id": key, "source": source, "summary": summary, "value": value,
             "timestamp": (end - timedelta(seconds=20 - i * 4)).isoformat()}
            for i, (key, source, summary, value) in enumerate(signals)]


def storage_signals(observed):
    before = observed["before"]
    return [
        ("E1", "Storage probe", f"{before['bytes_used']} of {observed['quota_bytes']} bytes used", before["disk_percent"]),
        ("E2", "PostgreSQL payment write", before["db_code"], before["db_write"]),
        ("E3", "Payment endpoint", f"HTTP {before['http_status']} on POST /payments", before["http_status"]),
        ("E4", "Backup inventory", "Active backup files share the simulated storage budget", observed["backups"]),
        ("E5", "Retention configuration", "Backup retention job was disabled in the fixture", observed["retention_enabled"]),
    ]


def diagnose(evidence, scenario="payment_outage"):
    signals = {item["id"]: item["value"] for item in evidence}
    if scenario in ADDITIONAL_RUNBOOKS:
        spec = ADDITIONAL_RUNBOOKS[scenario]
        signature = spec.get("signature")
        if signature:
            confirmed = all(signals.get(key) == value for key, value in signature.items())
        else:
            confirmed = (signals.get("E1") == "Seq Scan" and signals.get("E2", 0) > 0
                         and signals.get("E3") is False)
        if not confirmed:
            return None
        ids = ["E3", "E2", "E1"] if signature else ["E1", "E2", "E3"]
        return {"summary": spec["cause"], "dependencies": ["Client", "Payment API", "PostgreSQL"],
                "hypotheses": [{"branch": "Database", "hypothesis": spec["cause"], "status": "supported",
                                "supports": ids, "contradictions": [], "missing": []}],
                "whys": [{"answer": why, "evidence": [id]} for id, why in zip(ids, spec["whys"], strict=True)]}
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
    scenario = incident["alert"]["scenario"]
    runbook = runbook_for(scenario)
    body = {
        "version": version, "target": TARGET, "runbook": runbook["id"],
        "runbook_version": runbook["version"], "retention_days": days,
        "worker_hash": hashlib.sha256(WORKER.read_bytes()).hexdigest(),
        "cause": incident["rca"]["summary"],
        "evidence_ids": sorted({key for why in incident["rca"]["whys"] for key in why["evidence"]}),
        "prerequisites": ["Verify retention policy and archive capacity.", "Capture a pre-change manifest."],
        "actions": ["Archive eligible synthetic files", "Save enabled retention configuration"],
        "expected": "Restore payment writes and free capacity while preserving retained backups.",
        "risks": ["Recovery files move location. Verify access and hashes before a real change."],
        "tests": ["Disk â‰¤ 80%", "SQL write", "Payment API", "Database and archive integrity", "Retention setting"],
        "rollback": ["Use the verified manifest to restore files and prior retention configuration.",
                     "Check available active storage prior to restoring files."],
    }
    if scenario in ADDITIONAL_RUNBOOKS:
        del body["retention_days"]
        spec = ADDITIONAL_RUNBOOKS[scenario]
        body.update({key: spec[key] for key in ("prerequisites", "expected", "risks", "tests", "rollback")})
        body.update(option=days, option_label=OPTIONS[scenario][days], actions=[OPTIONS[scenario][days]])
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


def knowledge_records(incidents):
    records = []
    for incident in incidents:
        if incident["status"] == "approved":
            run = approved_run(incident)
            records.append({"id": incident["id"], "title": incident["rca"]["summary"],
                            "service": incident["alert"]["service"], "version": incident["plan"]["version"],
                            "retention_days": incident["plan"].get("retention_days"),
                            "scenario": incident["alert"]["scenario"],
                            "approved_at": incident["approval"]["timestamp"], "run_id": run["id"],
                            "validation_status": "sandbox-tested and reviewer-approved"})
    return records




def advance(incident, expected_status, history, vector_ranker=None):
    status = incident["status"]
    scenario = incident["alert"]["scenario"]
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
        incident["rca"] = diagnose(incident["evidence"], scenario)
        if incident["rca"]:
            incident["rca"]["assessment"] = assess(incident["evidence"])
        incident["status"] = "diagnosed" if incident["rca"] else "escalated"
        event(incident, "Correlated dependency evidence and ranked the hypotheses." if incident["rca"]
              else "Escalated because current evidence does not support a root cause.")
    elif status == "diagnosed":
        current_service = incident["alert"]["service"]
        incident["retrieval"], incident["retrieval_mode"] = retrieve(
            incident["evidence"], runbook_for(scenario), history, current_service, vector_ranker
        )
        incident["plan"] = make_plan(incident, next(iter(OPTIONS[scenario])) if scenario in OPTIONS else 7, 1)
        incident["plans"].append(incident["plan"])
        incident["status"] = "planned"
        event(incident, "Retrieved service-matched guidance and proposed plan v1.")
    elif status == "planned":
        plan = incident["plan"]
        source = WORKER.read_bytes()
        option = plan.get("option") if scenario in OPTIONS else plan.get("retention_days")
        options = OPTIONS.get(scenario, RETENTION)
        if (plan["target"] != TARGET or plan["runbook"] != runbook_for(scenario)["id"] or option not in options
                or hashlib.sha256(source).hexdigest() != plan["worker_hash"]
                or digest({k: v for k, v in plan.items() if k != "hash"}) != plan["hash"]):
            incident["status"] = "escalated"
            event(incident, "Policy blocked this plan or its recorded worker version. Incident escalated.")
            return
        event(incident, f"Policy accepted {plan['runbook']} for sandbox run v{plan['version']}.")
        try:
            result = invoke_worker(option, scenario=scenario)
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


def review(incident, decision, version, plan_hash, run_id, reason, days=None, option=None):
    if incident["status"] != "review":
        raise WorkflowError("This incident is not awaiting review.")
    plan = incident["plan"]
    run = active_run(incident)
    if (version, plan_hash, run_id) != (plan["version"], plan["hash"], run["id"]):
        raise WorkflowError("This decision refers to a stale plan or test run.")
    if decision == "edit":
        scenario = incident["alert"]["scenario"]
        if scenario in OPTIONS:
            if not isinstance(option, str) or option not in OPTIONS[scenario] or option == plan["option"]:
                raise WorkflowError("Select a different supported remediation option.", 400)
        elif type(days) is not int or days not in RETENTION or days == plan["retention_days"]:
            raise WorkflowError("Select a different allowed retention period.", 400)
        next_version = version + 1
        incident["plan"] = make_plan(incident, option if scenario in OPTIONS else days, next_version)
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
