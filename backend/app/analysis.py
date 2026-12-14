from datetime import datetime

import networkx as nx

from .llm import suggest


def correlate(s):
    a = s["alert_details"]
    graph = nx.DiGraph()
    graph.add_edge(a["service"].lower(), a["host"].lower())
    timeline = sorted(s["evidence"], key=lambda e: e["timestamp"])
    independent = [e for e in timeline if e["source"] != "grafana"]
    anomalies = [
        e["evidence_id"]
        for e in independent
        if e["metric_name"] == "error" or e["value"] >= 95
    ]
    return {
        "dependency_graph": list(map(list, graph.edges)),
        "incident_timeline": [e["evidence_id"] for e in timeline],
        "anomalies": anomalies,
    }


def reason(s):
    a = s["alert_details"]
    timeline = sorted(s["evidence"], key=lambda e: e["timestamp"])

    def time(e):
        return datetime.fromisoformat(e["timestamp"])

    errors = [
        e
        for e in timeline
        if e["source"] == "graylog"
        and e["value"].startswith("SQLITE_FULL")
        and abs((time(e) - datetime.fromisoformat(a["timestamp"])).total_seconds())
        <= 120
    ]
    disk = [
        e
        for e in timeline
        if e["source"] == "zabbix"
        and errors
        and 0 <= (time(errors[-1]) - time(e)).total_seconds() <= 60
    ]
    if not errors:
        from .findings import assess

        return assess(s)

    def ids(items):
        return [x["evidence_id"] for x in items]

    support = ids([x for x in disk if x["value"] == 100] + errors)
    against = ids([x for x in disk if x["value"] < 95])
    strong = bool(errors and disk and disk[-1]["value"] == 100 and not against)
    why = []
    if errors:
        why.append(
            {
                "finding": "SQLite reported a storage limit during the write.",
                "evidence": ids(errors),
            }
        )
    if strong:
        why.append(
            {
                "finding": "Reported disk utilization reached 100% just before the error.",
                "evidence": ids(disk[-1:]),
            }
        )
    categories = {
        "Infrastructure": "Storage capacity exhausted",
        "Application": "Unexpected write volume",
        "Database": "Per-database page limit",
        "Network": "Connectivity loss",
        "Configuration and deployment": "Quota change",
        "External dependencies": "Unavailable storage provider",
        "Operational processes": "Retention failure",
    }
    missing = ["Mount mapping", "Page quota", "Growth and retention history"]
    hypotheses = []
    for n, (category, label) in enumerate(categories.items(), 1):
        hypotheses.append(
            {
                "hypothesis_id": f"H{n}",
                "category": category,
                "description": label,
                "supporting_evidence": support
                if n == 1
                else ids(errors)
                if n == 3
                else [],
                "contradicting_evidence": against if n == 1 else [],
                "missing_evidence": missing
                if n == 1
                else ["Direct evidence for " + label.lower()],
                "confidence": "moderate" if strong and n == 1 else "low",
                "status": "supported"
                if n == 1 and strong
                else "contradicted"
                if n == 1 and against
                else "inconclusive",
            }
        )
    critique = suggest(
        "Critique storage attribution. Return concern (string) and veto (boolean).",
        {
            "observed": why,
            "contradictions": against,
            "context_only": s["historical_context"][:1],
        },
    )
    sufficient = strong and critique.get("veto", False) is False
    report = {
        "summary": a["summary"],
        "severity": a["severity"],
        "services": [a["service"]],
        "business_impact": "Unquantified",
        "timeline": s["incident_timeline"],
        "evidence_references": support,
        "fishbone": categories,
        "hypotheses": hypotheses,
        "whys": why,
        "assessment": "Probable storage exhaustion"
        if sufficient
        else "Cause unresolved",
        "limitations": "A full disk and a write error do not establish the affected mount or explain growth. Historical findings are context only.",
        "missing": missing,
        "diagnostic": "Verify mount mapping, quota and growth history.",
        "corrective": "Evaluate capacity in a synthetic database"
        if sufficient
        else "Collect additional evidence",
        "contributing_factors": "Unconfirmed",
    }
    return {
        "hypotheses": hypotheses,
        "fishbone_analysis": categories,
        "five_whys_analysis": why,
        "evidence_verification": {"sufficient": sufficient, "critique": critique},
        "rca_report": report,
    }
