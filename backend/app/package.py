"""Generate an authorized review archive. No executable deployment entrypoint."""

import hashlib
import io
import json
import zipfile
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from .config import digest, now


def pdf(package):
    out = io.BytesIO()
    report = package["report"]
    approval = package["approval"]
    result = package["validation"]
    doc = SimpleDocTemplate(
        out,
        pagesize=A4,
        topMargin=68,
        bottomMargin=55,
        leftMargin=47,
        rightMargin=47,
        title="Incident investigation",
    )
    flow = []

    def line(value, size=10, bold=False, color="#21384c", after=6):
        style = ParagraphStyle(
            "body",
            fontName="Helvetica-Bold" if bold else "Helvetica",
            fontSize=size,
            leading=size * 1.32,
            spaceAfter=after,
            textColor=HexColor(color),
        )
        flow.append(Paragraph(escape(str(value)), style))

    def heading(title):
        flow.append(Spacer(1, 8))
        line(title, 12, True, "#087164")

    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(HexColor("#122d42"))
        canvas.rect(0, 795, 596, 47, fill=1, stroke=0)
        canvas.setFillColorRGB(1, 1, 1)
        canvas.setFont("Helvetica-Bold", 11)
        canvas.drawString(47, 813, "TRACEWELL    /    INVESTIGATION REPORT")
        canvas.drawRightString(548, 813, report.get("origin", "unknown").upper())
        canvas.setFillColor(HexColor("#4c657b"))
        canvas.setFont("Helvetica", 9)
        canvas.drawString(
            47,
            28,
            "Sandbox validation only. Production resolution has not been verified.",
        )
        canvas.drawRightString(548, 28, str(doc.page))
        canvas.restoreState()

    line(report["summary"], 20, True)
    line(
        f"{approval['incident_id']}   /   {report['severity'].upper()}   /   RCA v{approval['report_version']}",
        9,
    )
    heading("Assessment")
    line(report["assessment"], 14, True)
    line(report["limitations"])
    for why in report["whys"]:
        line(why["finding"] + "  [" + ", ".join(why["evidence"]) + "]")
    heading("Alternative explanations")
    for h in report["hypotheses"]:
        line(
            f"{h['description']}  /  {h['status']}  /  {h['confidence']} confidence",
            10,
            False,
            after=3,
        )
    heading("Open questions")
    line(report["diagnostic"])
    heading("Reviewed experiment")
    line(package["plan"]["patch"], 12, True)
    line(
        f"{result['tests_passed']} of {result['tests_total']} checks passed. Write result changed from {result['baseline_metrics']['write']} to {result['post_remediation_metrics']['write']}."
    )
    line(
        "Risk: "
        + package["plan"]["risk"]
        + ". Rollback: "
        + package["plan"]["rollback"]
        + "."
    )
    line(f"Approved by {approval['actor']} at {approval['at']}.", 9)
    line("Plan SHA-256   " + approval["hash"], 8)
    doc.build(flow, onFirstPage=decorate, onLaterPages=decorate)
    return out.getvalue()


def review_zip(pkg, state):
    report, plan, validation, approval = [
        pkg[k] for k in ("report", "plan", "validation", "approval")
    ]
    if (
        approval.get("hash") != digest(plan)
        or approval.get("validation_hash") != digest(validation)
        or approval.get("report_hash") != digest(report)
    ):
        raise ValueError("Unbound package")

    def encode(x):
        return json.dumps(
            x, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()

    def sha(x):
        return hashlib.sha256(x).hexdigest()

    refs = [
        {
            k: x[k]
            for k in [
                "evidence_id",
                "source",
                "timestamp",
                "source_record_id",
                "raw_data_reference",
                "origin",
            ]
            if k in x
        }
        for x in state["evidence"]
    ]
    items = {
        "incident-summary.json": encode(
            {
                "incident_id": state["incident_id"],
                "summary": report["summary"],
                "severity": report["severity"],
                "origin": report.get("origin"),
            }
        ),
        "rca-report.pdf": pdf(pkg),
        "rca-report.json": encode(report),
        "evidence-references.json": encode(refs),
        "incident-timeline.json": encode(report["timeline"]),
        "fishbone-analysis.json": encode(report["fishbone"]),
        "five-whys-analysis.json": encode(report["whys"]),
        "remediation-plan.json": encode(plan),
        "remediation-plan.md": (
            "# Synthetic test steps\n\n"
            + "\n".join("- " + step for step in plan["steps"])
        ).encode(),
        "configuration-patches/fixture.sql": plan["patch"].encode(),
        "rollback-recommendations.md": plan["rollback"].encode(),
        "risk-assessment.md": plan["risk"].encode(),
        "sandbox-execution-logs/pytest.txt": "\n".join(
            validation["execution_logs"]
        ).encode(),
        "validation-results.json": encode(validation),
        "before-after-metrics.json": encode(
            {k: validation[k] for k in ["baseline_metrics", "post_remediation_metrics"]}
        ),
        "approval-record.json": encode(approval),
    }
    # The tested configuration is numeric and reconstructible. No shell script is needed.
    manifest = {
        "incident_id": state["incident_id"],
        "report_version": approval["report_version"],
        "remediation_version": plan["version"],
        "plan_hash": approval["hash"],
        "approval_id": approval["approval_id"],
        "validation_id": validation["validation_id"],
        "created_at": now(),
        "evidence_references": report["timeline"],
        "limitations": validation["limitations"],
        "rca_review_status": "approved",
        "remediation_validation_status": "sandbox_validated",
        "production_execution": False,
        "production_resolution": "not_verified",
        "sha256": {k: sha(v) for k, v in items.items()},
    }
    items["manifest.json"] = encode(manifest)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for k, v in items.items():
            z.writestr(k, v)
    return out.getvalue()
