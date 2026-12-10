"""Durable, evidence-driven incident workflow for the local proof of concept."""

import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from knowledge import retrieve
from rca_model import load_model, predict
from telemetry import features, generate_for_alert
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


WHY = {
    "payment_outage": [
        ("The synthetic alert shows a spike in payment errors.", ["T1"]),
        ("The database log contains PostgreSQL disk-full errors.", ["T2"]),
        ("Disk utilization and I/O wait increased during the incident.", ["T1", "T3"]),
        ("The configuration snapshot shows backup retention disabled.", ["T5"]),
    ],
    "payment_lock": [
        ("The synthetic alert shows failed payment writes.", ["T1"]),
        ("The database log contains lock-timeout errors.", ["T2"]),
        ("Lock waits increased while a maintenance transaction remained open.", ["T3", "T5"]),
    ],
    "payment_lookup": [
        ("The lookup latency increased alongside rows examined per request.", ["T4"]),
        ("The configuration snapshot shows the lookup index is missing.", ["T5"]),
    ],
    "payment_permissions": [
        ("The synthetic alert shows failed payment writes.", ["T1"]),
        ("The database log shows insufficient privilege.", ["T2"]),
        ("The role configuration shows the required INSERT grant is absent.", ["T5"]),
    ],
    "payment_schema": [
        ("The synthetic alert shows failed payment writes.", ["T1"]),
        ("The database log shows an undefined column.", ["T2"]),
        ("The configuration snapshot records a mismatch between the release and schema.", ["T5"]),
    ],
}


def diagnose(evidence):
    decision = predict(features(evidence), load_model())
    label = decision["label"]
    if label is None:
        return None, decision
    cause = ("Storage exhaustion prevented the payment database from accepting writes."
             if label == "payment_outage" else ADDITIONAL_RUNBOOKS[label]["cause"])
    present = {record["id"] for record in evidence}
    drivers = list(dict.fromkeys(signal["evidence_id"] for signal in decision["signals"]))
    return {
        "summary": cause, "classification": decision,
        "dependencies": ["Client", "Payment API", "PostgreSQL"],
        "hypotheses": [{"branch": "Database", "hypothesis": cause, "status": "model-supported",
                        "supports": drivers, "contradictions": [], "missing": []}],
        "whys": [{"answer": why, "evidence": ids} for why, ids in WHY[label] if set(ids) <= present],
    }, decision


def make_plan(incident, days, version):
    scenario = incident["rca"]["classification"]["label"]
    runbook = runbook_for(scenario)
    body = {
        "version": version, "target": TARGET, "scenario": scenario, "runbook": runbook["id"],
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
                "runs": [], "approval": None, "model_decision": None, "timeline": [], "collection_attempts": 0}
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
        for attempt in (1, 2):
            incident["collection_attempts"] += 1
            incident["evidence"] = generate_for_alert(incident["alert"])
            event(incident, f"Synthetic collection attempt {attempt} returned {len(incident['evidence'])} evidence streams.")
            if incident["evidence"]:
                incident["status"] = "collected"
                return
        incident["status"] = "escalated"
        _, incident["model_decision"] = diagnose([])
        event(incident, "Escalated because the simulator returned no evidence.")
    elif status == "collected":
        incident["rca"], incident["model_decision"] = diagnose(incident["evidence"])
        incident["status"] = "diagnosed" if incident["rca"] else "escalated"
        event(incident, "The trained model inferred a cause from synthetic evidence." if incident["rca"]
              else "The model abstained. Escalated without a corrective plan.")
    elif status == "diagnosed":
        scenario = incident["rca"]["classification"]["label"]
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
        if plan["scenario"] != scenario:
            incident["status"] = "escalated"
            event(incident, "The plan does not match the independently selected sandbox fault. Execution blocked.")
            return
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
        scenario = plan["scenario"]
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
