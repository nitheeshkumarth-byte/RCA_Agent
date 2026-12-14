"""Signals are observations. A log match alone does not establish a root cause."""

import re

from .llm import suggest


def assess(s):
    observations = [e for e in s["evidence"] if e["source"] != "grafana"]
    categories = {
        "Infrastructure": ("Resource pressure", r"cpu|memory|oom"),
        "Application": ("Connection pool exhaustion", r"pool|waiter"),
        "Database": ("Long-running database query", r"query|statement timeout"),
        "Network": ("Connectivity degradation", r"tcp|packet loss|dns"),
        "Configuration and deployment": (
            "Invalid application settings",
            r"configuration|parse error|startup",
        ),
        "External dependencies": ("Upstream failure", r"upstream|dependency"),
        "Operational processes": ("Recent maintenance", r"maintenance|retention"),
    }
    hypotheses = []
    for idx, (category, (label, pattern)) in enumerate(categories.items(), 1):
        support = []
        contra = []
        for e in observations:
            if e.get("metric_name") == "error" and re.search(
                pattern, str(e["value"]), re.IGNORECASE
            ):
                support.append(e["evidence_id"])
            if idx == 1 and e.get("metric_name") in ("cpu", "memory"):
                if e["value"] >= 95:
                    support.append(e["evidence_id"])
                elif e["value"] < 60 and re.search(
                    e["metric_name"], s["alert_details"]["summary"], re.IGNORECASE
                ):
                    contra.append(e["evidence_id"])
        hypotheses.append(
            {
                "hypothesis_id": f"H{idx}",
                "category": category,
                "description": label,
                "supporting_evidence": support,
                "contradicting_evidence": contra,
                "missing_evidence": ["Independent confirmation of " + label.lower()],
                "status": "investigating" if support and not contra else "inconclusive",
                "confidence": "low",
            }
        )
    hypotheses.sort(key=lambda h: -len(h["supporting_evidence"]))
    top = hypotheses[0]
    context = [
        {"id": e["evidence_id"], "finding": e["finding"]}
        for e in observations
        if e["evidence_id"] in s["anomalies"]
    ][:10]
    critique = (
        suggest(
            "Return a diagnostic question in question and a list of cited observation IDs in citations. Do not assert a cause.",
            context,
        )
        if context
        else {}
    )
    citations = critique.get("citations")
    if (
        not isinstance(citations, list)
        or not citations
        or not all(isinstance(c, str) and c in s["anomalies"] for c in citations)
        or not isinstance(critique.get("question"), str)
    ):
        critique = {}
    fish = {h["category"]: h["description"] for h in hypotheses}
    a = s["alert_details"]
    report = {
        "summary": a["summary"],
        "severity": a["severity"],
        "services": [a["service"]],
        "business_impact": "Unquantified",
        "timeline": s["incident_timeline"],
        "fishbone": fish,
        "hypotheses": hypotheses,
        "whys": [],
        "assessment": "Cause unresolved",
        "limitations": "Signals identify symptoms. Independent causal evidence is missing.",
        "missing": top["missing_evidence"],
        "diagnostic": "Investigate " + top["description"].lower()
        if top["supporting_evidence"]
        else "Request independent monitoring records",
        "corrective": "Hold remediation for engineering review",
        "contributing_factors": "Unconfirmed",
    }
    return {
        "hypotheses": hypotheses,
        "fishbone_analysis": fish,
        "five_whys_analysis": [],
        "evidence_verification": {"sufficient": False, "critique": critique},
        "rca_report": report,
    }
