"""Local incident console and authenticated alert API."""

import hmac
import io
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from postgres_store import PostgresStore
from rca_model import load_model
from sandbox import OPTIONS, RETENTION
from workflow import SCENARIOS, WorkflowError, advance, approved_run, now, review

STAGES = [
    ("received", "Detect"), ("collected", "Investigate"), ("diagnosed", "Diagnose"),
    ("planned", "Plan"), ("review", "Sandbox & review"), ("approved", "Handoff"),
]
STATUSES = {**dict(STAGES), "rejected": "Rejected", "escalated": "Escalated"}
MAX_BODY = 16_384


def is_json(request):
    mimetype = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    return mimetype == "application/json" or (mimetype.startswith("application/") and mimetype.endswith("+json"))


async def read_payload(request: Request):
    if not is_json(request):
        raise HTTPException(415, "Send a JSON request body.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Request body is too large.")
        body.extend(chunk)
    try:
        return json.loads(body)
    except ValueError:
        return None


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
    if decision == "edit" and "retention_days" in data:
        numbers.append(data.get("retention_days"))
    if any(not re.fullmatch(r"[0-9]{1,8}", str(number)) for number in numbers):
        raise WorkflowError("Version and retention must be integers.", 400)
    version = int(numbers[0])
    days = int(numbers[1]) if len(numbers) == 2 else None
    reason = data.get("reason", "")
    if not isinstance(reason, str) or len(reason) > 500:
        raise WorkflowError("Keep reviewer feedback within 500 characters.", 400)
    if decision == "reject" and not reason.strip():
        raise WorkflowError("Provide a reason for rejection.", 400)
    return decision, version, data.get("plan_hash"), data.get("run_id"), reason.strip(), days, data.get("option")


def export_package(incident):
    run = approved_run(incident)
    manifest = {"incident_id": incident["id"], "validation_status": "sandbox-tested and reviewer-approved",
                "plan": incident["plan"], "approval": incident["approval"],
                "sandbox_run": {key: value for key, value in run.items() if key != "reproduction_source"}}
    plan = incident["plan"]
    setting = plan.get("option_label") or f'{plan.get("retention_days")}-day retention'
    guide = "\n".join([
        f"# Operations handoff for {incident['id']}", "", "Status: Sandbox-tested and reviewer-approved.",
        "Production resolution: unverified.", "", f"Probable cause: {plan['cause']}",
        f"Evidence: {', '.join(plan['evidence_ids'])}", f"Approved plan: v{plan['version']} ({plan['hash']})",
        f"Sandbox run: {run['id']}", f"Remediation: {setting}", "",
        "## Preparation", *[f"- {item}" for item in plan["prerequisites"]],
        "## Sandbox-tested steps", *[f"- {item}" for item in plan["actions"]],
        "## Risk", *[f"- {item}" for item in plan["risks"]],
        "## Validation", *[f"- {item}" for item in plan["tests"]],
        "## Rollback guidance", *[f"- {item}" for item in plan["rollback"]],
        "", "Run the packaged reproduction script only in the disposable fixture environment recorded in the sandbox report.",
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


def get_store(request: Request) -> PostgresStore:
    return request.app.state.store


def create_app(database_url=None):
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        dsn = database_url or os.environ.get("RCA_DATABASE_URL")
        if not dsn:
            raise RuntimeError(
                "Set RCA_DATABASE_URL before starting FastAPI on the host, "
                "or run 'docker compose up --build' for the complete stack. See README.md."
            )
        application.state.store = await run_in_threadpool(PostgresStore, dsn)
        load_model()
        yield

    app = FastAPI(title="Synthetic RCA Workbench", redoc_url=None, lifespan=lifespan)
    app.add_middleware(SessionMiddleware, secret_key=secrets.token_hex(32), same_site="strict")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "workbench"])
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
        return JSONResponse({"error": str(error)}, status_code=error.status)

    @app.get("/session")
    def session(request: Request):
        if "csrf" not in request.session:
            request.session["csrf"] = secrets.token_urlsafe(24)
        return {"csrf": request.session["csrf"]}

    def authorize_write(request):
        token = request.headers.get("X-CSRF-Token", "")
        if not request.session.get("csrf") or not hmac.compare_digest(request.session["csrf"].encode(), token.encode()):
            raise HTTPException(403, "Invalid reviewer session token.")

    @app.get("/")
    def index(request: Request):
        if "text/html" in request.headers.get("accept", "").lower():
            return RedirectResponse(os.environ.get("RCA_DASHBOARD_URL", "http://127.0.0.1:8511/"))
        return {"api": "Synthetic RCA Workbench", "docs": "/docs"}

    @app.get("/model")
    def model():
        artifact = load_model()
        return {key: artifact[key] for key in ("algorithm", "version", "threshold", "training_cases", "validation")}

    @app.get("/incidents")
    def queue(store: PostgresStore = Depends(get_store)):
        incidents = store.list()
        return {"incidents": [{key: item[key] for key in ("id", "alert", "status")} for item in incidents],
                "knowledge": store.knowledge(), "stages": STAGES, "statuses": STATUSES, "retentions": RETENTION,
                "scenarios": SCENARIOS, "options": OPTIONS}

    @app.post("/demo", status_code=201)
    def demo(request: Request, data=Depends(read_payload), store: PostgresStore = Depends(get_store)):
        authorize_write(request)
        if not isinstance(data, dict):
            raise WorkflowError("Expected a demo scenario.", 400)
        alert = validated_alert({"id": "PAY-" + uuid4().hex[:10].upper(), "host": "local-demo",
                                 "service": "payments", "severity": "critical", "timestamp": now(),
                                 "scenario": data.get("scenario")})
        incident, _ = store.create(alert)
        return incident

    @app.post("/investigate")
    def investigate(request: Request, data=Depends(read_payload), store: PostgresStore = Depends(get_store)):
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

    @app.get("/incidents/{incident_id}")
    def detail(incident_id: str, store: PostgresStore = Depends(get_store)):
        return store.get(incident_id)

    @app.post("/incidents/{incident_id}/advance")
    def next_stage(request: Request, incident_id: str, data=Depends(read_payload),
                   store: PostgresStore = Depends(get_store)):
        authorize_write(request)
        if not isinstance(data, dict):
            raise WorkflowError("Expected a workflow state.", 400)
        history = store.knowledge()
        incident = store.change(
            incident_id, lambda item: advance(item, data.get("status"), history, store.vector_ranker)
        )
        return incident

    @app.post("/incidents/{incident_id}/review")
    def decide(request: Request, incident_id: str, data=Depends(read_payload),
               store: PostgresStore = Depends(get_store)):
        authorize_write(request)
        fields = decision_fields(data)
        incident = store.change(incident_id, lambda item: review(item, *fields))
        return incident

    @app.get("/incidents/{incident_id}/package")
    def package(incident_id: str, store: PostgresStore = Depends(get_store)):
        artifact = export_package(store.get(incident_id))
        return Response(artifact.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{incident_id}-approved-handoff.zip"'
        })

    @app.get("/health")
    def health(store: PostgresStore = Depends(get_store)):
        return {"status": "ok", "mode": "sandbox-only", "database": store.backend,
                "pgvector": store.backend == "postgresql"}

    return app


app = create_app()

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("RCA_PORT", "5080")))
