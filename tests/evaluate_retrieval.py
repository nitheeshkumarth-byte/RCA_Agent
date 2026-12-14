"""Run only in a dedicated test DB. Each invocation creates isolated evaluation tenants."""

import json
import math
import os
import statistics
import time
from pathlib import Path

from sqlalchemy import text

from backend.app.config import uid
from backend.app.database import engine, insert, tenants
from backend.app.inference import embed, model, provider
from backend.app.rag import ingest, retrieval
from backend.app.retrievers import KEYWORD, SEMANTIC

root = Path(__file__).parent
data = json.loads((root / "data/retrieval.json").read_text())
assert engine.dialect.name == "postgresql" and os.getenv("RCA_EVAL") == "1"
tenant, other = uid(), uid()


def add(c, t, source, kind, title, body, readers=None, approved=True):
    doc = {
        "title": title,
        "text": body,
        "source": source,
        "author": "evaluation",
        "version": 1,
        "kind": kind,
        "approved": approved,
        "readers": readers or [],
        "evidence_references": ["obs-" + source],
    }
    outcome = ingest(c, {"tenant_id": t}, doc, source)
    if approved:
        assert outcome["embedded"] == 1, outcome


with engine.begin() as c:
    for t in (tenant, other):
        c.execute(insert(tenants).values(id=t, name=t))
    for doc in data["documents"]:
        add(c, tenant, *doc)
    add(
        c,
        tenant,
        "restricted",
        "incident",
        "Private disk",
        "Confidential ledger SQLITE_FULL",
        ["alice"],
    )
    add(
        c,
        other,
        "foreign",
        "incident",
        "Cross tenant",
        "Confidential ledger SQLITE_FULL",
    )
    add(
        c,
        tenant,
        "draft",
        "incident",
        "Draft",
        "Confidential ledger SQLITE_FULL",
        approved=False,
    )
    print("Seeded", flush=True)
    vec = embed("database write failure", tenant)
    params = {
        "tenant": tenant,
        "actor": "bob",
        "terms": "ledger",
        "runbook": False,
        "live": False,
        "model": model(),
        "vec": json.dumps(vec),
    }
    c.exec_driver_sql("SET LOCAL enable_seqscan=off")
    plans = {}
    for name, sql in [("gin", KEYWORD), ("hnsw", SEMANTIC)]:
        plan = "\n".join(c.scalars(text("EXPLAIN (ANALYZE, BUFFERS) " + sql), params))
        plans[name] = plan
        print(
            name,
            [line.strip() for line in plan.splitlines() if "Index" in line],
            flush=True,
        )
    assert (
        c.scalar(
            text("select count(*) from knowledge_embeddings where tenant=:t"),
            {"t": tenant},
        )
        == len(data["documents"]) + 1
    )


def run(q, mode, actor=None):
    start = time.perf_counter()
    result = retrieval.invoke(
        {"tenant": tenant, "query": q, "mode": mode, "actor": actor}
    )
    duration = (time.perf_counter() - start) * 1000
    for h in result["hits"]:
        assert (
            h["scope"] == tenant
            and h["approved"]
            and h["source"] not in {"foreign", "draft"}
        )
        assert h["source"] != "restricted" or actor == "alice"
    return result, duration


assert run("restricted", "adaptive", "alice")[0]["hits"][0]["source"] == "restricted"
for mode in ["keyword", "semantic", "hybrid", "reranked", "adaptive"]:
    for actor in ("bob", None):
        run("Confidential ledger SQLITE_FULL", mode, actor)
metrics = {}
details = []
for mode in ["keyword", "semantic", "hybrid", "reranked", "adaptive"]:
    samples = []
    for q, expected in data["queries"]:
        result, duration = run(q, mode)
        got = [h["source"] for h in result["hits"]]
        relevance = [int(k in expected) for k in got]
        dcg = sum(rel / math.log2(i + 2) for i, rel in enumerate(relevance))
        ideal = sum(1 / math.log2(i + 2) for i in range(min(3, len(expected))))
        citations = [
            h["evidence_references"] == ["obs-" + h["source"]]
            and h["text"]
            == next(x[3] for x in data["documents"] if x[0] == h["source"])
            for h in result["hits"]
        ]
        samples.append(
            {
                "recall": sum(relevance) / len(expected),
                "precision": sum(relevance) / 3,
                "mrr": 1 / (1 + relevance.index(1)) if any(relevance) else 0,
                "ndcg": dcg / ideal,
                "ms": duration,
            }
        )
        details.append(
            {
                "mode": mode,
                "query": q,
                "got": got,
                "expected": expected,
                "latency_ms": round(duration, 2),
                "valid_citations": sum(citations),
                "trace": result["trace"],
            }
        )
    metrics[mode] = {
        k: round(statistics.mean(x[k] for x in samples), 4) for k in samples[0]
    }
    metrics[mode]["p95_ms"] = round(
        sorted(x["ms"] for x in samples)[math.ceil(len(samples) * 0.95) - 1], 2
    )
    print(mode, metrics[mode], flush=True)
out = {
    "queries": len(data["queries"]),
    "documents": len(data["documents"]),
    "model": model(),
    "provider": provider(),
    "metrics": metrics,
    "details": details,
}
Path("docs/retrieval_results.json").write_text(json.dumps(out, indent=2))
Path(".cache/plans.json").write_text(json.dumps(plans, indent=2))
