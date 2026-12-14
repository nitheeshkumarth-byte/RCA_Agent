import json
import pathlib

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Column,
    ForeignKey,
    Integer,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    insert,
    select,
)
from sqlalchemy.orm import registry

from .config import db, digest, env, now, uid

engine = create_engine(db, pool_pre_ping=True)
mapper = registry()
meta = mapper.metadata


def base():
    return [
        Column("id", String, primary_key=True, default=uid),
        Column("created", String, default=now, index=True),
    ]


tenants = Table("tenants", meta, *base(), Column("name", String, unique=True))


def scope():
    return Column("tenant", ForeignKey("tenants.id"), index=True, nullable=False)


cases = Table(
    "incidents",
    meta,
    *base(),
    scope(),
    Column("event", String, nullable=False),
    Column("status", String, index=True),
    Column("data", JSON),
    Column("pending", JSON),
    Column("revision", Integer, default=0),
    UniqueConstraint("tenant", "event"),
)


class Incident:
    pass


mapper.map_imperatively(Incident, cases)
shared = [
    "users",
    "roles",
    "permissions",
    "monitoring_integrations",
    "knowledge_documents",
    "knowledge_chunks",
    "knowledge_embeddings",
    "ticket_integrations",
]
events = [
    "incident_events",
    "investigations",
    "investigation_steps",
    "evidence",
    "evidence_relationships",
    "incident_timelines",
    "hypotheses",
    "fishbone_analyses",
    "five_whys_analyses",
    "rca_reports",
    "rca_report_versions",
    "remediation_plans",
    "remediation_versions",
    "policy_evaluations",
    "sandbox_executions",
    "validation_results",
    "validation_test_cases",
    "review_requests",
    "review_decisions",
    "tool_execution_logs",
    "agent_execution_logs",
    "audit_logs",
    "investigation_metrics",
]
tables = {}
for name in shared + events:
    extra = (
        [Column("embedding", Vector(1024))] if name == "knowledge_embeddings" else []
    )
    tables[name] = Table(
        name,
        meta,
        *base(),
        scope(),
        Column(
            "incident", ForeignKey("incidents.id"), index=True, nullable=name in shared
        ),
        Column("key", String, nullable=False),
        Column("version", Integer, default=1),
        Column("payload", JSON),
        *extra,
        UniqueConstraint("tenant", "key"),
    )


def log(c, name, s, data, key=None, **extra):
    t = tables[name]
    tenant = s["tenant_id"]
    i = s.get("incident_id")
    k = (i or "") + ":" + (key or uid())
    if not c.scalar(select(t.c.id).where(t.c.tenant == tenant, t.c.key == k)):
        c.execute(
            insert(t).values(
                tenant=tenant,
                incident=i,
                key=k,
                payload=data,
                version=s.get("remediation_version") or 1,
                **extra,
            )
        )


def rows(c, name, tenant, i=None):
    t = tables[name]
    q = select(t).where(t.c.tenant == tenant)
    if i:
        q = q.where(t.c.incident == i)
    return c.execute(q.order_by(t.c.created)).mappings().all()


def archive(s, data):
    key = s["tenant_id"] + "/" + s["incident_id"] + "/" + digest(data) + ".json"
    body = json.dumps(data).encode()
    if bucket := env("S3_BUCKET"):
        import boto3

        boto3.client("s3", endpoint_url=env("S3_ENDPOINT")).put_object(
            Bucket=bucket, Key=key, Body=body, ServerSideEncryption="AES256"
        )
    else:
        path = pathlib.Path(env("ARTIFACT_DIR", "artifacts")) / key
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(body)
    return key
