import json
from contextlib import asynccontextmanager
from pathlib import Path

import jwt
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from .config import Alert, Decision, Document, db, demo, digest, env, now, uid
from .database import cases, engine, insert, log, meta, rows, select, tenants
from .graph import matches
from .management import (
    Integration,
    configuration,
    configure,
    documents,
    rebuild,
    registry,
)
from .rag import ingest, retrieval
from .worker import initialize_checkpoints, process

local = "00000000-0000-4000-8000-000000000001"


@asynccontextmanager
async def lifespan(app):
    initialize_checkpoints()
    if demo:
        if db.startswith("sqlite"):
            meta.create_all(engine)
        with engine.begin() as c:
            if not c.scalar(select(tenants.c.id).where(tenants.c.id == local)):
                c.execute(insert(tenants).values(id=local, name="Lab"))
                ingest(
                    c,
                    {"tenant_id": local},
                    {
                        "title": "Storage triage",
                        "text": "SQLITE_FULL write failure. Compare filesystem utilization with the database page quota. Confirm the mount and preserve existing rows before evaluating capacity.",
                        "source": "Lab handbook §4",
                        "kind": "runbook",
                        "approved": True,
                        "author": "Lab",
                        "version": 1,
                    },
                    "seed",
                )
    else:
        if not all(
            env(k)
            for k in [
                "ISSUER",
                "AUDIENCE",
                "JWKS_URL",
                "BROKER_URL",
                "OPA_URL",
                "S3_BUCKET",
            ]
        ) or not db.startswith("postgresql"):
            raise RuntimeError("Enterprise configuration incomplete")
    yield


app = FastAPI(title="Incident workbench", lifespan=lifespan)
if env("OTEL_EXPORTER_OTLP_ENDPOINT"):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)


def identity(authorization: str = Header("")):
    if demo:
        return local, "lab-engineer", ["admin"]
    try:
        scheme, token = authorization.split()
        if scheme.lower() != "bearer":
            raise ValueError()
        key = jwt.PyJWKClient(env("JWKS_URL")).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=env("AUDIENCE"),
            issuer=env("ISSUER"),
            options={"require": ["exp", "sub", "tenant_id"]},
        )
        roles = claims["realm_access"]["roles"]
        if not isinstance(roles, list) or not all(
            isinstance(role, str) for role in roles
        ):
            raise TypeError()
        from uuid import UUID

        if str(UUID(claims["tenant_id"])) != claims["tenant_id"]:
            raise ValueError("Invalid tenant")
        aliases = {
            "administrator": "admin",
            "infrastructure-engineer": "engineer",
            "database-engineer": "engineer",
            "application-engineer": "engineer",
            "incident-reviewer": "reviewer",
            "observer": "viewer",
        }
        return claims["tenant_id"], claims["sub"], [aliases.get(r, r) for r in roles]
    except (jwt.PyJWTError, KeyError, ValueError, AttributeError, TypeError):
        raise HTTPException(401, "Authentication required") from None


authenticated = Depends(identity)


def require(*allowed):
    def check(user=authenticated):
        if not set(user[2]).intersection((*allowed, "admin")):
            raise HTTPException(403)
        return user

    return Depends(check)


read = require("viewer", "reviewer", "engineer")
write = require("engineer")
reviewer = require("reviewer")
curator = require("curator")
administrator = require("admin")


def dispatch(bg, i, v):
    if env("BROKER_URL"):
        process.delay(i, v)
    else:
        bg.add_task(process.run, i, v)


def get(c, i, u):
    r = c.execute(select(cases).where(cases.c.tenant == u[0], cases.c.id == i)).first()
    if not r:
        raise HTTPException(404)
    return r


@app.get("/api/health")
def health():
    with engine.connect() as c:
        c.execute(select(1))
    return {
        "mode": "demo" if demo else "enterprise",
        "sandbox": env("SANDBOX", "preview" if demo else "docker"),
    }


@app.post("/api/incidents", status_code=202)
@app.post("/api/webhooks/alerts", status_code=202)
def create(a: Alert, bg: BackgroundTasks, u=write):
    if a.fixture and not demo:
        raise HTTPException(403)
    if not a.fixture and not any(a.host in x["hosts"] for x in registry(u[0]).values()):
        raise HTTPException(403, "Host outside monitoring scope")
    from .rag import redact

    a.summary = redact(a.summary)
    i = uid()
    s = {
        "tenant_id": u[0],
        "incident_id": i,
        "correlation_id": uid(),
        "alert_details": a.model_dump(mode="json"),
    }
    try:
        with engine.begin() as c:
            c.execute(
                insert(cases).values(
                    id=i, tenant=u[0], event=a.event_id, status="queued", data=s
                )
            )
            log(c, "incident_events", s, s["alert_details"])
            log(c, "audit_logs", s, {"actor": u[1], "action": "received", "at": now()})
    except IntegrityError:
        with engine.connect() as c:
            existing = c.scalar(
                select(cases.c.id).where(
                    cases.c.tenant == u[0], cases.c.event == a.event_id
                )
            )
            if not existing:
                raise HTTPException(403)
            return {"id": existing, "duplicate": True}
    dispatch(bg, i, 0)
    return {"id": i, "duplicate": False}


@app.get("/api/incidents")
def listing(u=read):
    with engine.connect() as c:
        return [
            dict(id=r.id, status=r.status, created=r.created, **r.data["alert_details"])
            for r in c.execute(
                select(cases)
                .where(cases.c.tenant == u[0])
                .order_by(cases.c.created.desc())
                .limit(200)
            )
        ]


@app.get("/api/incidents/{i}")
def detail(i: str, u=read):
    with engine.connect() as c:
        r = get(c, i, u)
        return dict(
            **r.data,
            status=r.status,
            revision=r.revision,
            steps=[x["payload"] for x in rows(c, "investigation_steps", u[0], i)],
            audit=[x["payload"] for x in rows(c, "audit_logs", u[0], i)],
            reports=[x["payload"] for x in rows(c, "rca_report_versions", u[0], i)],
        )


@app.post("/api/incidents/{i}/review", status_code=202)
def decide(i: str, d: Decision, bg: BackgroundTasks, u=reviewer):
    if (d.action == "edit") != (d.pages is not None):
        raise HTTPException(422, "Edit requires a new page limit")
    with engine.begin() as c:
        r = get(c, i, u)
        s = r.data
        if (
            r.status != "review"
            or d.version != s["remediation_version"]
            or d.hash != s["remediation_hash"]
        ):
            raise HTTPException(409, "Stale review")
        decision = dict(**d.model_dump(), actor=u[1], at=now())
        if d.action == "approve" and not matches(s, decision):
            raise HTTPException(409, "Isolated validation required")
        if not c.execute(
            update(cases)
            .where(
                cases.c.id == i,
                cases.c.status == "review",
                cases.c.revision == r.revision,
            )
            .values(status="queued", pending=decision, revision=r.revision + 1)
        ).rowcount:
            raise HTTPException(409)
        log(c, "audit_logs", s, decision)
    dispatch(bg, i, r.revision + 1)
    return {"queued": True}


@app.post("/api/incidents/{i}/{action}")
def control(i: str, action: str, bg: BackgroundTasks, u=write):
    if action not in ("recover", "cancel"):
        raise HTTPException(404)
    with engine.begin() as c:
        r = get(c, i, u)
        if (
            action == "recover"
            and r.status == "running"
            and db.startswith("postgresql")
        ):
            from sqlalchemy import text

            if not c.scalar(
                text("select pg_try_advisory_xact_lock(hashtextextended(:id,0))"),
                {"id": i},
            ):
                raise HTTPException(409, "Investigation is active")
            log(c, "audit_logs", r.data, {"actor": u[1], "action": action, "at": now()})
            bg.add_task(dispatch_recovery, i, r.revision)
            return {"status": "recovering"}
        if (
            r.status not in ("queued", "running", "failed", "review")
            or action == "recover"
            and r.status not in ("failed", "queued")
        ):
            raise HTTPException(409)
        status = "cancelled" if action == "cancel" else "queued"
        if not c.execute(
            update(cases)
            .where(
                cases.c.id == i,
                cases.c.revision == r.revision,
                cases.c.status == r.status,
            )
            .values(status=status, revision=r.revision + 1)
        ).rowcount:
            raise HTTPException(409)
        log(c, "audit_logs", r.data, {"actor": u[1], "action": action, "at": now()})
    if status == "queued":
        dispatch(bg, i, r.revision + 1)
    return {"status": status}


def dispatch_recovery(i, revision):
    if env("BROKER_URL"):
        process.delay(i, revision)
    else:
        process.run(i, revision)


@app.get("/api/incidents/{i}/package")
def package(i: str, u=read):
    with engine.connect() as c:
        r = get(c, i, u)
        if r.status != "approved" or not matches(r.data, r.data["package"]["approval"]):
            raise HTTPException(409)
        result = r.data["package"]
        if (
            result["plan"] != r.data["remediation_plan"]
            or result["validation"] != r.data["validation_results"]
            or result["approval"] != r.data["reviewer_feedback"][-1]
            or result["report"] != r.data["rca_report"]
            or result["production_verified"] is not False
        ):
            raise HTTPException(409, "Package integrity mismatch")
        return result


@app.get("/api/incidents/{i}/archive")
def download(i: str, u=read):
    from fastapi import Response

    from .package import review_zip

    approved = package(i, u)
    if "approval_id" not in approved["approval"]:
        raise HTTPException(409, "Legacy JSON package only")
    with engine.connect() as c:
        data = review_zip(approved, get(c, i, u).data)
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{i}-remediation.zip"',
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/knowledge")
def add(doc: Document, u=curator):
    with engine.begin() as c:
        outcome = ingest(
            c,
            {"tenant_id": u[0]},
            dict(**doc.model_dump(), author=u[1]),
            digest(doc.model_dump()),
        )
    return {"indexed": doc.approved, **outcome}


@app.get("/api/knowledge")
def search(q: str, u=read):
    result = retrieval.invoke({"query": q[:300], "tenant": u[0], "actor": u[1]})
    for hit in result["hits"]:
        hit.pop("readers", None)
    for field in ("actor", "tenant", "started"):
        result.pop(field, None)
    return result


@app.get("/api/knowledge/documents")
def list_documents(u=read):
    return documents(u)


@app.post("/api/knowledge/documents/{identifier}/reindex")
def reindex_doc(identifier: str, u=curator):
    return rebuild(identifier, u)


@app.get("/api/integrations")
def integrations(u=administrator):
    return configuration(u)


@app.post("/api/integrations/{source}")
def set_integration(source: str, request: Integration, u=administrator):
    return configure(source, request, u)


@app.get("/api/incidents/{i}/events")
def events(i: str, u=read):
    import time

    from fastapi.responses import StreamingResponse

    initial = detail(i, u)

    def stream():
        previous = None
        for n in range(40):
            state = detail(i, u) if n else initial
            signature = (state["revision"], state["status"], len(state["steps"]))
            if signature != previous:
                yield "data: " + json.dumps(state) + "\n\n"
                previous = signature
            if state["status"] not in ("queued", "running"):
                break
            time.sleep(0.75)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )


@app.get("/api/analytics")
def analytics(u=read):
    from collections import Counter
    from datetime import datetime
    from statistics import mean

    with engine.connect() as c:
        statuses = Counter(
            c.scalars(select(cases.c.status).where(cases.c.tenant == u[0]))
        )
        runs = [x["payload"] for x in rows(c, "investigation_metrics", u[0])]
        alerts = {
            x.id: (datetime.fromisoformat(x.created), x.data["alert_details"])
            for x in c.execute(select(cases).where(cases.c.tenant == u[0]))
        }
        first = {}
        for x in rows(c, "investigation_metrics", u[0]):
            first.setdefault(x["incident"], x["payload"]["seconds"])
        draft = {}
        for x in rows(c, "rca_report_versions", u[0]):
            draft.setdefault(
                x["incident"],
                (
                    datetime.fromisoformat(x["created"]) - alerts[x["incident"]][0]
                ).total_seconds(),
            )
        tests = [
            r["payload"]["validation_results"]
            for r in rows(c, "validation_results", u[0])
            if r["payload"]["validation_results"]["runtime"] == "docker"
        ]
    synthetic = sum(bool(a.get("fixture")) for _, a in alerts.values())
    decisions = statuses["approved"] + statuses["rejected"]
    return {
        "synthetic": synthetic,
        "live": len(alerts) - synthetic,
        "severity": dict(Counter(a["severity"] for _, a in alerts.values())),
        "trends": dict(
            Counter(
                t.date().isoformat()
                for t, _ in sorted(alerts.values(), key=lambda v: v[0])
            )
        ),
        "draft_seconds": round(mean(draft.values()), 3) if draft else None,
        "investigation_seconds": round(mean(first.values()), 3) if first else None,
        "pass_rate": f"{sum(t['status'] == 'passed' for t in tests) / len(tests):.1%}"
        if tests
        else None,
        "approval_rate": f"{statuses['approved'] / decisions:.1%}"
        if decisions
        else None,
        "statuses": dict(statuses),
        "runs": len(runs),
        "mean_seconds": sum(r["seconds"] for r in runs) / len(runs) if runs else None,
    }


if Path("frontend/dist").exists():
    app.mount("/", StaticFiles(directory="frontend/dist", html=True))
