"""Local incident console and authenticated alert API."""

import hmac
import io
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, session, url_for

from sandbox import RETENTION
from workflow import Store, WorkflowError, active_run, advance, approved_run, now, review

SCENARIOS = ("payment_outage", "missing_evidence")
STAGES = [
    ("received", "Detect"), ("collected", "Investigate"), ("diagnosed", "Diagnose"),
    ("planned", "Plan"), ("review", "Sandbox & review"), ("approved", "Handoff"),
]
STATUSES = {**dict(STAGES), "rejected": "Rejected", "escalated": "Escalated"}


def validated_alert(value):
    if not isinstance(value, dict) or set(value) != {"id", "host", "service", "severity", "timestamp", "scenario"}:
        raise WorkflowError("Expected id, host, service, severity, timestamp and scenario.", 400)
    if any(not isinstance(v, str) or len(v) > 120 for v in value.values()):
        raise WorkflowError("Alert fields must be short strings.", 400)
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value["id"])
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value["host"])
            or value["service"] != "payments" or value["severity"] not in ("warning", "critical")
            or value["scenario"] not in SCENARIOS):
        raise WorkflowError("Alert fields are outside the supported demo values.", 400)
    try:
        timestamp = datetime.fromisoformat(value["timestamp"])
        if timestamp.utcoffset() is None or timestamp > datetime.now(timezone.utc):
            raise ValueError
        utc = timestamp.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        raise WorkflowError("Supply a timezone-aware timestamp in the past or present.", 400) from None
    return {**value, "timestamp": utc}


def decision_fields(data):
    if not isinstance(data, dict):
        raise WorkflowError("Expected a review object.", 400)
    decision = data.get("decision")
    if decision not in ("approve", "edit", "reject"):
        raise WorkflowError("Unknown review decision.", 400)
    numbers = [data.get("version")]
    if decision == "edit":
        numbers.append(data.get("retention_days"))
    if any(not re.fullmatch(r"[0-9]{1,8}", str(number)) for number in numbers):
        raise WorkflowError("Version and retention must be integers.", 400)
    version = int(numbers[0])
    days = int(numbers[1]) if decision == "edit" else None
    reason = data.get("reason", "")
    if not isinstance(reason, str) or len(reason) > 500:
        raise WorkflowError("Keep reviewer feedback within 500 characters.", 400)
    if decision == "reject" and not reason.strip():
        raise WorkflowError("Provide a reason for rejection.", 400)
    return decision, version, data.get("plan_hash"), data.get("run_id"), reason.strip(), days


def export_package(incident):
    run = approved_run(incident)
    manifest = {"incident_id": incident["id"], "validation_status": "sandbox-tested and reviewer-approved",
                "plan": incident["plan"], "approval": incident["approval"],
                "sandbox_run": {key: value for key, value in run.items() if key != "reproduction_source"}}
    plan = incident["plan"]
    guide = "\n".join([
        f"# Operations handoff for {incident['id']}", "", "Status: Sandbox-tested and reviewer-approved.",
        "Production resolution: unverified.", "", f"Probable cause: {plan['cause']}",
        f"Evidence: {', '.join(plan['evidence_ids'])}", f"Approved plan: v{plan['version']} ({plan['hash']})",
        f"Sandbox run: {run['id']}", f"Retention: {plan['retention_days']} days.", "",
        "## Preparation", *[f"- {item}" for item in plan["prerequisites"]],
        "## Sandbox-tested steps", *[f"- {item}" for item in plan["actions"]],
        "## Risk", *[f"- {item}" for item in plan["risks"]],
        "## Validation", *[f"- {item}" for item in plan["tests"]],
        "## Rollback guidance", *[f"- {item}" for item in plan["rollback"]],
        "", "The packaged script reproduces this run in an empty local directory with synthetic data.",
    ])
    result = io.BytesIO()
    with ZipFile(result, "w", ZIP_DEFLATED) as archive:
        archive.writestr("handoff.md", guide)
        archive.writestr("approved-plan.json", json.dumps(manifest, indent=2))
        archive.writestr("rca-and-evidence.json", json.dumps(
            {key: incident[key] for key in ("rca", "evidence", "retrieval", "timeline")}, indent=2))
        archive.writestr("sandbox_reproduction.py", run["reproduction_source"])
    result.seek(0)
    return result


def create_app(db_path=None):
    app = Flask(__name__)
    app.config.update(SECRET_KEY=secrets.token_hex(32), SESSION_COOKIE_SAMESITE="Strict",
                      MAX_CONTENT_LENGTH=16_384, TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"])
    store = Store(db_path or os.environ.get("RCA_DB", Path(__file__).parent / ".rca" / "incidents.sqlite3"))
    webhook_token = os.environ.get("RCA_WEBHOOK_TOKEN", "")

    @app.after_request
    def protect(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; script-src 'self'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @app.errorhandler(WorkflowError)
    def handle_error(error):
        if request.is_json or request.path == "/investigate":
            return jsonify(error=error.args[0]), error.status
        return render_template("error.html", error=error.args[0]), error.status

    def csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    def authorize_write():
        token = request.headers.get("X-CSRF-Token", "") if request.is_json else request.form.get("csrf", "")
        if not session.get("csrf") or not hmac.compare_digest(session["csrf"].encode(), token.encode()):
            abort(403)

    @app.get("/")
    def index():
        return render_template("index.html", incidents=store.list(), statuses=STATUSES,
                               knowledge=store.knowledge(), csrf=csrf())

    @app.post("/demo")
    def demo():
        authorize_write()
        alert = validated_alert({"id": "PAY-" + uuid4().hex[:10].upper(), "host": "local-demo",
                                 "service": "payments", "severity": "critical", "timestamp": now(),
                                 "scenario": request.form.get("scenario")})
        store.create(alert)
        return redirect(url_for("detail", incident_id=alert["id"]), 303)

    @app.post("/investigate")
    def investigate():
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer ") or not webhook_token or not hmac.compare_digest(
            webhook_token.encode(), authorization[7:].encode()
        ):
            return jsonify(error="A valid webhook bearer token is required."), 401
        alert = validated_alert(request.get_json(silent=True))
        incident, created = store.create(alert)
        history = store.knowledge()
        automatic_states = {"received", "collected", "diagnosed", "planned"}

        def process_current_stage(item):
            if item["status"] in automatic_states:
                advance(item, item["status"], history)

        for _ in automatic_states:
            if incident["status"] not in automatic_states:
                break
            incident = store.change(incident["id"], process_current_stage)
        return jsonify(incident), 201 if created else 200

    @app.get("/incidents/<incident_id>")
    def detail(incident_id):
        incident = store.get(incident_id)
        if request.accept_mimetypes.best == "application/json":
            return jsonify(incident)
        return render_template("incident.html", i=incident, history=incident["runs"],
                               run=active_run(incident), stages=STAGES, statuses=STATUSES,
                               retentions=RETENTION, csrf=csrf())

    @app.post("/incidents/<incident_id>/advance")
    def next_stage(incident_id):
        authorize_write()
        data = request.get_json(silent=True) if request.is_json else request.form
        if not hasattr(data, "get"):
            raise WorkflowError("Expected a workflow state.", 400)
        history = store.knowledge()
        incident = store.change(incident_id, lambda item: advance(item, data.get("status"), history))
        return jsonify(incident) if request.is_json else redirect(url_for("detail", incident_id=incident_id), 303)

    @app.post("/incidents/<incident_id>/review")
    def decide(incident_id):
        authorize_write()
        data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
        fields = decision_fields(data)
        incident = store.change(incident_id, lambda item: review(item, *fields))
        return jsonify(incident) if request.is_json else redirect(url_for("detail", incident_id=incident_id), 303)

    @app.get("/incidents/<incident_id>/package")
    def package(incident_id):
        return send_file(export_package(store.get(incident_id)), mimetype="application/zip", as_attachment=True,
                         download_name=f"{incident_id}-approved-handoff.zip")

    @app.get("/health")
    def health():
        return jsonify(status="ok", mode="sandbox-only")

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("RCA_PORT", "5080")), debug=False)
