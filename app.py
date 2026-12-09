"""Local incident console and authenticated alert API."""

import hmac
import io
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from sandbox import RETENTION
from workflow import Store, WorkflowError, active_run, advance, approved_run, now, review

SCENARIOS = ("payment_outage", "missing_evidence")
STAGES = [
    ("received", "Detect"), ("collected", "Investigate"), ("diagnosed", "Diagnose"),
    ("planned", "Plan"), ("review", "Sandbox & review"), ("approved", "Handoff"),
]
STATUSES = {**dict(STAGES), "rejected": "Rejected", "escalated": "Escalated"}
ROOT = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(ROOT / "templates"))
MAX_BODY = 16_384


def is_json(request):
    mimetype = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    return mimetype == "application/json" or (mimetype.startswith("application/") and mimetype.endswith("+json"))


async def read_payload(request: Request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Request body is too large.")
        body.extend(chunk)
    try:
        if is_json(request):
            return json.loads(body)
        return dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True))
    except ValueError:
        return None


def wants_json(request):
    ranked = []
    for index, entry in enumerate(request.headers.get("accept", "").split(",")):
        media, _, params = entry.strip().partition(";")
        match = re.search(r"(?:^|;)\s*q=([0-9.]+)(?:;|$)", params)
        try:
            quality = float(match[1]) if match else 1
        except ValueError:
            continue
        if 0 < quality <= 1:
            ranked.append((quality, -index, media.lower()))
    return bool(ranked) and max(ranked)[2] == "application/json"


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
    app = FastAPI(title="Incident Workbench", redoc_url=None)
    app.add_middleware(SessionMiddleware, secret_key=secrets.token_hex(32), same_site="strict")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    database_url = os.environ.get("RCA_DATABASE_URL")
    if db_path is None and database_url:
        from postgres_store import PostgresStore

        store = PostgresStore(database_url)
    else:
        store = Store(db_path or os.environ.get("RCA_DB", ROOT / ".rca" / "incidents.sqlite3"))
    app.state.storage_label = "PostgreSQL + pgvector" if store.backend == "postgresql" else "SQLite local demo"
    webhook_token = os.environ.get("RCA_WEBHOOK_TOKEN", "")

    @app.middleware("http")
    async def protect(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path not in {"/docs", "/docs/oauth2-redirect"}:
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'self'; script-src 'self'; form-action 'self'; "
                "base-uri 'none'; frame-ancestors 'none'"
            )
        return response

    @app.exception_handler(WorkflowError)
    def handle_error(request, error):
        if is_json(request) or wants_json(request) or request.url.path == "/investigate":
            return JSONResponse({"error": str(error)}, status_code=error.status)
        return TEMPLATES.TemplateResponse(request, "error.html", {"error": str(error)}, status_code=error.status)

    def csrf(request):
        if "csrf" not in request.session:
            request.session["csrf"] = secrets.token_urlsafe(24)
        return request.session["csrf"]

    def authorize_write(request, data):
        token = request.headers.get("X-CSRF-Token", "") if is_json(request) else (data or {}).get("csrf", "")
        if not request.session.get("csrf") or not hmac.compare_digest(request.session["csrf"].encode(), token.encode()):
            raise HTTPException(403, "Invalid reviewer session token.")

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return TEMPLATES.TemplateResponse(request, "index.html", {
            "incidents": store.list(), "statuses": STATUSES, "knowledge": store.knowledge(), "csrf": csrf(request)
        })

    @app.post("/demo", status_code=303, response_class=RedirectResponse)
    def demo(request: Request, data=Depends(read_payload)):
        if not isinstance(data, dict):
            raise WorkflowError("Expected a demo scenario.", 400)
        authorize_write(request, data)
        alert = validated_alert({"id": "PAY-" + uuid4().hex[:10].upper(), "host": "local-demo",
                                 "service": "payments", "severity": "critical", "timestamp": now(),
                                 "scenario": data.get("scenario")})
        store.create(alert)
        return RedirectResponse(request.url_for("detail", incident_id=alert["id"]), 303)

    @app.post("/investigate")
    def investigate(request: Request, data=Depends(read_payload)):
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer ") or not webhook_token or not hmac.compare_digest(
            webhook_token.encode(), authorization[7:].encode()
        ):
            return JSONResponse({"error": "A valid webhook bearer token is required."}, status_code=401)
        alert = validated_alert(data if is_json(request) else None)
        incident, created = store.create(alert)
        history = store.knowledge()
        automatic_states = {"received", "collected", "diagnosed", "planned"}

        def process_current_stage(item):
            if item["status"] in automatic_states:
                advance(item, item["status"], history, store.vector_ranker)

        for _ in automatic_states:
            if incident["status"] not in automatic_states:
                break
            incident = store.change(incident["id"], process_current_stage)
        return JSONResponse(incident, status_code=201 if created else 200)

    @app.get("/incidents/{incident_id}", response_class=HTMLResponse)
    def detail(request: Request, incident_id: str):
        incident = store.get(incident_id)
        if wants_json(request):
            return JSONResponse(incident)
        return TEMPLATES.TemplateResponse(request, "incident.html", {
            "i": incident, "history": incident["runs"], "run": active_run(incident), "stages": STAGES,
            "statuses": STATUSES, "retentions": RETENTION, "csrf": csrf(request)
        })

    @app.post("/incidents/{incident_id}/advance")
    def next_stage(request: Request, incident_id: str, data=Depends(read_payload)):
        authorize_write(request, data)
        if not isinstance(data, dict):
            raise WorkflowError("Expected a workflow state.", 400)
        history = store.knowledge()
        incident = store.change(
            incident_id, lambda item: advance(item, data.get("status"), history, store.vector_ranker)
        )
        if is_json(request):
            return JSONResponse(incident)
        return RedirectResponse(request.url_for("detail", incident_id=incident_id), 303)

    @app.post("/incidents/{incident_id}/review")
    def decide(request: Request, incident_id: str, data=Depends(read_payload)):
        authorize_write(request, data)
        fields = decision_fields(data)
        incident = store.change(incident_id, lambda item: review(item, *fields))
        if is_json(request):
            return JSONResponse(incident)
        return RedirectResponse(request.url_for("detail", incident_id=incident_id), 303)

    @app.get("/incidents/{incident_id}/package")
    def package(incident_id: str):
        artifact = export_package(store.get(incident_id))
        return Response(artifact.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{incident_id}-approved-handoff.zip"'
        })

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "sandbox-only", "database": store.backend,
                "pgvector": store.backend == "postgresql"}

    return app


if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=int(os.environ.get("RCA_PORT", "5080")))
