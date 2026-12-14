"""Synthetic capacity probe. The fixture insertions are rolled back."""

import json
import os
from pathlib import Path

from sqlalchemy import text

from backend.app.config import uid
from backend.app.database import engine, insert, tenants
from backend.app.retrievers import KEYWORD, SEMANTIC

assert os.environ.get("RCA_EVAL") == "1" and engine.dialect.name == "postgresql"
t = uid()
with engine.connect() as c:
    c.execute(insert(tenants).values(id=t, name=t))
    c.execute(
        text("""insert into knowledge_chunks(id,tenant,key,payload,created,version)
 select gen_random_uuid()::text,:t, i::text,
 json_build_object('approved',true,'ref',md5(i::text),'title','Resource check',
 'text',case when i=131 then 'rarekeyword' else 'normal readings' end),now(),1
 from generate_series(1,5000) i"""),
        {"t": t},
    )
    c.execute(
        text("""insert into knowledge_embeddings(id,tenant,key,payload,embedding,created,version)
 select gen_random_uuid()::text,:t,i::text,json_build_object('ref',md5(i::text),'model','scale-only'),
 array(select random()::real from generate_series(1,1024) j where i>0)::vector,now(),1
 from generate_series(1,5000) i"""),
        {"t": t},
    )
    c.exec_driver_sql("ANALYZE knowledge_chunks")
    c.exec_driver_sql("ANALYZE knowledge_embeddings")
    params = {
        "tenant": t,
        "actor": None,
        "runbook": False,
        "live": False,
        "terms": "rarekeyword",
        "model": "scale-only",
        "vec": json.dumps([0.1] * 1024),
    }
    plans = {}
    for name, sql in [("gin", KEYWORD), ("hnsw", SEMANTIC)]:
        plan = "\n".join(c.scalars(text("EXPLAIN (ANALYZE, BUFFERS) " + sql), params))
        plans[name] = plan.replace(t, "test-tenant").replace(
            params["vec"].replace(", ", ","), "[vector]"
        )
        print(
            name,
            [
                line.strip()[:120]
                for line in plan.splitlines()
                if "Index Scan" in line or "Execution Time" in line
            ],
        )
    Path("docs/index_plans.json").write_text(json.dumps(plans, indent=2))
    c.rollback()
    assert "ix_chunks_fts" in plans["gin"] and "ix_embedding_hnsw" in plans["hnsw"]
