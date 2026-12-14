"""Run against an empty, dedicated PostgreSQL evaluation database only."""

import os

from alembic import command
from alembic.config import Config

from backend.app.config import uid
from backend.app.database import engine, insert, log, tenants
from backend.app.rag import retrieval

if os.environ.get("RCA_EVAL") != "1" or not engine.url.database.startswith("upgrade_"):
    raise RuntimeError("Fresh evaluation DB required")
config = Config("alembic.ini")
command.upgrade(config, "001")
tenant = uid()
with engine.begin() as c:
    c.execute(insert(tenants).values(id=tenant, name="migration test"))
    state = {"tenant_id": tenant}
    doc = {
        "approved": True,
        "source": "LEGACY-57",
        "title": "Archive",
        "version": 1,
        "kind": "incident",
        "scope": tenant,
    }
    log(c, "knowledge_documents", state, doc, "original")
    log(
        c,
        "knowledge_chunks",
        state,
        dict(doc, ref="original", text="legacy archive storage quota", offset=0),
        "original",
    )
    log(
        c,
        "knowledge_embeddings",
        state,
        {"ref": "original"},
        "original",
        embedding=[0.25] * 1024,
    )
command.upgrade(config, "head")
with engine.connect() as c:
    assert (
        c.exec_driver_sql(
            "select vector_dims(embedding) from knowledge_embeddings"
        ).scalar()
        == 1024
    )
    assert c.exec_driver_sql("select count(*) from knowledge_documents").scalar() == 1
    assert (
        c.exec_driver_sql(
            "select count(*) from pg_indexes where indexname in ('ix_chunks_fts','ix_embedding_hnsw')"
        ).scalar()
        == 2
    )
assert (
    retrieval.invoke({"tenant": tenant, "query": "LEGACY-57"})["hits"][0]["ref"]
    == "original"
)
assert (
    retrieval.invoke({"tenant": tenant, "query": "quota", "mode": "keyword"})["hits"][
        0
    ]["source"]
    == "LEGACY-57"
)
print(
    "Legacy 001 metadata, text and 1024-vector preserved through head. GIN and HNSW installed."
)
