import asyncio
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .analysis import correlate, reason
from .collection import collect
from .config import digest, uid
from .database import archive, engine, log, rows
from .llm import suggest
from .rag import ingest, retrieval
from .sandbox.runtime import plan, policy, validate


def merge(left, right):
    return list({e["evidence_id"]: e for e in left + right}.values())


class State(TypedDict, total=False):
    incident_id: str
    tenant_id: str
    correlation_id: str
    alert_details: dict
    investigation_plan: list
    investigation_window: dict
    evidence: Annotated[list, merge]
    evidence_errors: list
    tool_logs: list
    dependency_graph: list
    anomalies: list
    incident_timeline: list
    historical_context: list
    retrieval_trace: list
    hypotheses: list
    fishbone_analysis: dict
    five_whys_analysis: list
    evidence_verification: dict
    rca_report: dict
    remediation_plan: dict
    remediation_version: int
    remediation_hash: str
    policy_results: dict
    sandbox_id: str
    validation_results: dict
    investigation_attempts: int
    remediation_attempts: int
    reviewer_feedback: list
    approval_status: str
    approval_version: int
    current_stage: str
    execution_metrics: dict
    package: dict
    versions: list
    ticket: dict


def investigate(s):
    n = s.get("investigation_attempts", 0) + 1
    result = asyncio.run(collect(dict(s, investigation_attempts=n)))
    with engine.begin() as c:
        for record in result["evidence"]:
            log(c, "evidence", s, record, record["evidence_id"])
        for entry in result["tool_logs"]:
            log(c, "tool_execution_logs", s, entry)
        import re

        for e in result["evidence"]:
            if e["metric_name"] == "error" and re.search(
                r"ignore previous|restart production|execute command",
                e["finding"],
                re.IGNORECASE,
            ):
                log(
                    c,
                    "audit_logs",
                    s,
                    {
                        "action": "untrusted instruction detected",
                        "evidence_id": e["evidence_id"],
                    },
                    e["evidence_id"],
                )
    return dict(
        **result,
        investigation_attempts=n,
        validation_results={},
        approval_status="pending",
    )


def history(s):
    q = (
        s["alert_details"]["summary"]
        + " "
        + " ".join(e["finding"] for e in s["evidence"] if e["metric_name"] == "error")
    )
    result = retrieval.invoke(
        {
            "tenant": s["tenant_id"],
            "query": q,
            "live": not s["alert_details"].get("fixture"),
        }
    )
    return {"historical_context": result["hits"], "retrieval_trace": result["trace"]}


def draft(s):
    ticket = {
        "reference": s["incident_id"],
        "status": "draft",
        "report": archive(s, s["rca_report"]),
    }
    with engine.begin() as c:
        log(c, "ticket_integrations", s, ticket, "draft")
        log(
            c,
            "rca_report_versions",
            s,
            s["rca_report"],
            str(s["investigation_attempts"]),
        )
    return {"ticket": ticket}


def diagnose(s):
    result = reason(s)
    result["rca_report"].update(
        report_version=s["investigation_attempts"],
        origin="synthetic" if s["alert_details"].get("fixture") else "live",
        historical_citations=[
            {k: d[k] for k in ("source", "ref", "version", "offset") if k in d}
            for d in s["historical_context"]
        ],
    )
    return result


def generate(s):
    v = s.get("remediation_version", 0) + 1
    feedback = (s.get("reviewer_feedback") or [{}])[-1]
    prev = s.get("remediation_plan", {}).get("pages", 64)
    if feedback.get("version") == v - 1 and feedback.get("action") in (
        "edit",
        "retest",
    ):
        pages = feedback.get("pages") or prev
    else:
        suggestion = suggest(
            "Propose integer pages 24 to 256 for a 64KiB SQLite test write, using test failures to revise.",
            {
                "previous": prev,
                "tests": s.get("validation_results", {}).get("tests"),
                "context": s["historical_context"][:1],
            },
        )
        pages = suggestion.get("pages", max(64, prev))
        if type(pages) != int or not 24 <= pages <= 256:
            pages = 64
    p = plan(s["incident_id"], v, pages)
    return {
        "remediation_plan": p,
        "remediation_version": v,
        "remediation_hash": digest(p),
        "remediation_attempts": s.get("remediation_attempts", 0) + 1,
        "approval_status": "pending",
        "validation_results": {},
        "sandbox_id": uid(),
    }


def test_plan(s):
    key = str(s["remediation_version"])
    with engine.begin() as c:
        for r in rows(c, "validation_results", s["tenant_id"], s["incident_id"]):
            if r["version"] == s["remediation_version"]:
                return r["payload"]
        if any(
            r["version"] == s["remediation_version"]
            for r in rows(c, "sandbox_executions", s["tenant_id"], s["incident_id"])
        ):
            raise RuntimeError("Uncertain previous execution")
        log(c, "sandbox_executions", s, {"id": s["sandbox_id"]}, key)
    result = validate(s)
    result["artifact_reference"] = archive(
        s, {"plan": s["remediation_plan"], "result": result}
    )
    result["execution_logs"] = result["execution_logs"][-15:]
    out = {
        "validation_results": result,
        "versions": s.get("versions", [])
        + [{"plan": s["remediation_plan"], "result": result}],
    }
    with engine.begin() as c:
        log(c, "validation_results", s, out, key)
        for name, passed in result["tests"].items():
            log(
                c,
                "validation_test_cases",
                s,
                {"name": name, "passed": passed},
                key + name,
            )
    return out


def matches(s, d):
    r = s["validation_results"]
    if "approval_id" in d and (
        d.get("incident_id") != s["incident_id"]
        or d.get("report_hash") != digest(s["rca_report"])
        or d.get("validation_hash") != digest(r)
        or d.get("validation_id") != r.get("validation_id")
        or d.get("report_version") != s["investigation_attempts"]
        or d.get("action") != "approve"
    ):
        return False
    return (
        d["version"] == r.get("version") == s["remediation_version"]
        and d["hash"]
        == r.get("hash")
        == s["remediation_hash"]
        == digest(s["remediation_plan"])
        and r["status"] == "passed"
        and r["runtime"] == "docker"
        and r["tests_total"] == r["tests_passed"] == 7
        and all(r["tests"].values())
    )


def review(s):
    d = interrupt({"hash": s["remediation_hash"], "version": s["remediation_version"]})
    if d["action"] == "approve" and not matches(s, d):
        raise ValueError("Unvalidated")
    d = dict(
        d,
        incident_id=s["incident_id"],
        report_version=s["investigation_attempts"],
        report_hash=digest(s["rca_report"]),
        validation_id=s["validation_results"]["validation_id"],
        validation_hash=digest(s["validation_results"]),
        approval_id=uid(),
    )
    return {
        "reviewer_feedback": s.get("reviewer_feedback", []) + [d],
        "approval_status": d["action"],
        "approval_version": d["version"] if d["action"] == "approve" else 0,
    }


def finalize(s):
    if not matches(s, s["reviewer_feedback"][-1]) or not policy(s)["allowed"]:
        raise ValueError("Integrity")
    package = {
        "report": s["rca_report"],
        "plan": s["remediation_plan"],
        "validation": s["validation_results"],
        "approval": s["reviewer_feedback"][-1],
        "production_verified": False,
    }
    package["reference"] = archive(s, package)
    with engine.begin() as c:
        ingest(
            c,
            s,
            {
                "title": s["alert_details"]["summary"],
                "text": s["rca_report"]["assessment"]
                + " "
                + " ".join(w["finding"] for w in s["five_whys_analysis"])
                + " "
                + s["remediation_plan"]["patch"]
                + " Sandbox validated only. No production verification.",
                "evidence_references": s["incident_timeline"],
                "approved": True,
                "author": package["approval"]["actor"],
                "source": s["incident_id"],
                "kind": "incident",
                "version": s["remediation_version"],
                "validation": "sandbox",
                "origin": s["rca_report"].get("origin", "unknown"),
            },
            "final",
        )
        log(c, "rca_reports", s, package, "final")
    return {"package": package, "approval_status": "approved"}


def route(s):
    action = s["approval_status"]
    if action == "approve":
        return "finalize"
    if action == "reject":
        return "reject"
    if action == "investigate":
        return "investigate" if s["investigation_attempts"] < 3 else "escalate"
    return retry(s)


def retry(s):
    return "generate" if s.get("remediation_attempts", 0) < 5 else "escalate"


def build(saver):
    g = StateGraph(State)
    for name, fn in {
        "investigate": investigate,
        "correlate": correlate,
        "retrieve": history,
        "reason": diagnose,
        "draft": draft,
        "generate": generate,
        "policy": lambda s: {"policy_results": policy(s)},
        "sandbox": test_plan,
        "human_review": review,
        "finalize": finalize,
        "reject": lambda s: {"approval_status": "rejected"},
        "escalate": lambda s: {"approval_status": "escalated"},
    }.items():
        g.add_node(name, fn)
    for a, b in [
        (START, "investigate"),
        ("investigate", "correlate"),
        ("correlate", "retrieve"),
        ("retrieve", "reason"),
        ("generate", "policy"),
        ("finalize", END),
        ("reject", END),
        ("escalate", END),
    ]:
        g.add_edge(a, b)
    g.add_conditional_edges(
        "reason",
        lambda s: (
            "draft"
            if s["evidence_verification"]["sufficient"]
            else "investigate"
            if s["investigation_attempts"] < 3
            else "escalate"
        ),
    )
    g.add_conditional_edges("draft", retry)
    g.add_conditional_edges(
        "policy", lambda s: "sandbox" if s["policy_results"]["allowed"] else retry(s)
    )
    g.add_conditional_edges(
        "sandbox",
        lambda s: (
            "human_review"
            if s["validation_results"]["status"] in ("passed", "preview")
            else retry(s)
        ),
    )
    g.add_conditional_edges("human_review", route)
    return g.compile(checkpointer=saver)
