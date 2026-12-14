"""Tenant-level controls. Endpoint URLs and credential references stay server-side."""

import json

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select, update

from mcp_servers.monitor import tools

from .config import Strict, env, now, uid
from .database import engine, log, rows, tables
from .inference import model, provider
from .rag import reindex
from .retrievers import accessible


class Integration(Strict):
    enabled: bool
    hosts: list[str] = Field(max_length=100)


def registry(tenant):
    mapping = json.loads(env("MONITORS", "{}")).get(tenant, {})
    t = tables["monitoring_integrations"]
    with engine.connect() as c:
        settings = c.scalars(select(t.c.payload).where(t.c.tenant == tenant)).all()
    for setting in settings:
        if setting.get("history"):
            continue
        route = mapping.get(setting["source"])
        if not route:
            continue
        allowed = setting["hosts"] if setting["enabled"] else []
        route["hosts"] = {
            h: route["hosts"][h] if isinstance(route["hosts"], dict) else {}
            for h in allowed
            if h in route["hosts"]
        }
    return mapping


def configuration(user):
    tenant = user[0]
    routes = registry(tenant)
    configured = json.loads(env("MONITORS", "{}")).get(tenant, {})
    with engine.connect() as c:
        calls = rows(c, "tool_execution_logs", tenant)
        settings = {
            r["payload"]["source"]: r["payload"]
            for r in rows(c, "monitoring_integrations", tenant)
            if not r["payload"].get("history")
        }
    services = []
    for tool, name in tools.items():
        route = configured.get(name, {})
        last = next(
            (
                r["payload"]
                for r in reversed(calls)
                if r["payload"].get("tool") == tool
                and r["payload"].get("origin") == "live"
            ),
            None,
        )
        services.append(
            {
                "name": name,
                "tool": tool,
                "configured": bool(route),
                "credential_present": bool(route and env(route["token_env"])),
                "available": list(route.get("hosts", {})),
                "hosts": list(routes.get(name, {}).get("hosts", {})),
                "enabled": settings.get(name, {}).get("enabled", bool(route)),
                "last": last,
            }
        )
    return {
        "services": services,
        "database": engine.dialect.name,
        "model": env("MODEL_PROVIDER", "rules"),
        "embedding": model(),
        "provider": provider(),
        "reranker": "remote"
        if env("RERANK_URL")
        else "onnx"
        if env("RERANK_DIR")
        else "off",
        "sandbox": env("SANDBOX", "preview"),
        "production_execution": False,
    }


def configure(name, request, user):
    tenant = user[0]
    route = json.loads(env("MONITORS", "{}")).get(tenant, {}).get(name)
    if (
        name not in tools.values()
        or not route
        or not set(request.hosts) <= set(route["hosts"])
    ):
        raise HTTPException(403, "Outside provisioned scope")
    if request.enabled and not request.hosts:
        raise HTTPException(422, "Select at least one host")
    payload = dict(request.model_dump(), source=name, actor=user[1], at=now())
    t = tables["monitoring_integrations"]
    with engine.begin() as c:
        if not c.execute(
            update(t)
            .where(t.c.tenant == tenant, t.c.key == ":" + name)
            .values(payload=payload, version=t.c.version + 1)
        ).rowcount:
            log(c, "monitoring_integrations", {"tenant_id": tenant}, payload, name)
        log(
            c,
            "monitoring_integrations",
            {"tenant_id": tenant},
            dict(payload, history=True),
            uid(),
        )
    return payload


def documents(user):
    with engine.connect() as c:
        return [
            dict(
                id=row["id"],
                created=row["created"],
                **{
                    k: v
                    for k, v in row["payload"].items()
                    if k not in ("text", "readers")
                },
            )
            for row in rows(c, "knowledge_documents", user[0])
            if accessible(row["payload"], user[1])
            or (
                not row["payload"]["approved"]
                and row["payload"].get("author") == user[1]
            )
        ]


def rebuild(identifier, user):
    t = tables["knowledge_documents"]
    with engine.begin() as c:
        doc = c.scalar(
            select(t.c.payload).where(t.c.tenant == user[0], t.c.id == identifier)
        )
        if not doc or not accessible(doc, user[1]):
            raise HTTPException(404)
        if not doc.get("document_key"):
            raise HTTPException(
                409, "Legacy metadata. Reingest the source file with a new version."
            )
        return reindex(c, user[0], doc)
