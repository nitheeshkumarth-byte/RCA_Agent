"""Scope every candidate before LIMIT, fusion, reranking or LLM access."""

import json
import re

import numpy as np
from rank_bm25 import BM25Okapi
from sqlalchemy import text

from .config import env
from .database import engine, rows
from .inference import api, embed, model, provider

ACCESS = """
 c.tenant=:tenant AND c.payload->>'approved'='true'
 AND (NOT :live OR coalesce(c.payload->>'origin','unknown')!='synthetic')
 AND (c.payload->>'document_key' IS NULL OR EXISTS (
 SELECT 1 FROM knowledge_documents d WHERE d.tenant=c.tenant AND d.key=c.payload->>'document_key'
 AND d.payload->>'approved'='true'
 AND (coalesce((d.payload->'readers')::jsonb,'[]'::jsonb)='[]'::jsonb
 OR (d.payload->'readers')::jsonb @> jsonb_build_array(cast(:actor as text)))))
 AND (coalesce((c.payload->'readers')::jsonb,'[]'::jsonb)='[]'::jsonb
 OR (c.payload->'readers')::jsonb @> jsonb_build_array(cast(:actor as text)))
 AND (NOT :runbook OR c.payload->>'kind'='runbook')
"""
FTS = "to_tsvector('english'::regconfig,coalesce(c.payload->>'title','') || ' ' || coalesce(c.payload->>'text',''))"
KEYWORD = f"""SELECT c.payload,ts_rank_cd({FTS},q) AS score
 FROM knowledge_chunks c CROSS JOIN websearch_to_tsquery('english', :terms) q
 WHERE {ACCESS} AND {FTS} @@ q
 ORDER BY score DESC,c.id LIMIT 30"""
SEMANTIC = f"""SELECT c.payload,1-(e.embedding <=> cast(:vec as vector)) AS score
 FROM knowledge_embeddings e CROSS JOIN LATERAL (
 SELECT c.payload FROM knowledge_chunks c
 WHERE e.tenant=c.tenant AND e.payload->>'ref'=c.payload->>'ref'
 AND {ACCESS} LIMIT 1
 ) c
 WHERE e.tenant=:tenant AND coalesce(e.payload->>'model','bge-m3')=:model
 ORDER BY e.embedding <=> cast(:vec as vector) LIMIT 30"""
EXACT = f"""SELECT c.payload FROM knowledge_chunks c WHERE {ACCESS}
 AND c.payload->>'kind'='incident' AND c.payload->>'source'=:q ORDER BY c.version DESC,c.created LIMIT 3"""


def tokens(value):
    return re.findall(r"[\w-]+", value.lower())[:48]


def accessible(doc, actor):
    return doc.get("approved") is True and (
        not doc.get("readers") or actor in doc["readers"]
    )


def local_docs(c, tenant, actor, runbook):
    allowed = {
        r["key"]
        for r in rows(c, "knowledge_documents", tenant)
        if accessible(r["payload"], actor)
    }
    return [
        d
        for r in rows(c, "knowledge_chunks", tenant)
        if accessible(d := r["payload"], actor)
        and (not d.get("document_key") or d["document_key"] in allowed)
        and (not runbook or d["kind"] == "runbook")
    ]


def candidates(s):
    tenant, q = s["tenant"], s["query"]
    actor = s.get("actor")
    words = tokens(q)
    runbook = s.get("filter_runbook", False) or s["strategy"] == "runbook"
    params = {
        "tenant": tenant,
        "actor": actor,
        "live": s.get("live", False),
        "runbook": runbook,
        "q": q,
        "terms": " OR ".join('"' + x + '"' for x in words),
    }
    pg = engine.dialect.name == "postgresql"
    ranks = {}
    docs = {}
    if not words:
        return [], {}, {}
    with engine.connect() as c:
        if pg:
            exact = c.scalars(text(EXACT), params).all()
        else:
            corpus = local_docs(c, tenant, actor, runbook)
            if s.get("live"):
                corpus = [d for d in corpus if d.get("origin") != "synthetic"]
            exact = [d for d in corpus if d["source"] == q and d["kind"] == "incident"]
        if exact and s.get("mode", "adaptive") == "adaptive":
            return exact[:3], {}, {}
        if s["strategy"] == "semantic" and s.get("mode") == "semantic":
            pass
        elif pg and env("KEYWORD_BACKEND", "postgres") != "bm25":
            ranks["postgres_fts"] = list(c.execute(text(KEYWORD), params))
        else:
            if pg:
                corpus = c.scalars(
                    text(f"SELECT c.payload FROM knowledge_chunks c WHERE {ACCESS}"),
                    params,
                ).all()
            terms = [tokens(d["title"] + " " + d["text"]) for d in corpus]
            if terms and any(terms):
                scores = BM25Okapi(terms).get_scores(words)
                ranks["bm25"] = [
                    (corpus[i], float(scores[i]))
                    for i in np.argsort(-scores)
                    if set(terms[i]) & set(words)
                ][:30]
        if env("OPENSEARCH_URL") and not s.get("offline"):
            result = api(
                "OPENSEARCH_URL",
                "/rca/_search",
                {
                    "size": 30,
                    "_source": False,
                    "query": {
                        "bool": {
                            "filter": [
                                {"term": {"scope.keyword": tenant}},
                                {"term": {"approved": True}},
                            ],
                            "must_not": [{"exists": {"field": "readers"}}],
                            "must": {"match": {"text": q}},
                        }
                    },
                },
            )
            ids = [r["_id"] for r in result["hits"]["hits"]]
            if ids:
                visible = (
                    c.scalars(
                        text(
                            f"SELECT c.payload FROM knowledge_chunks c WHERE {ACCESS} AND c.payload->>'ref'=ANY(:ids)"
                        ),
                        dict(params, ids=ids),
                    ).all()
                    if pg
                    else corpus
                )
                index = {d["ref"]: d for d in visible if not d.get("readers")}
                ranks["opensearch"] = [(index[k], 1) for k in ids if k in index]
    if (
        pg
        and not s.get("offline")
        and provider() != "off"
        and s["strategy"] != "keyword"
    ):
        vec = embed(q, tenant)
        with engine.connect() as c:
            c.exec_driver_sql("SET LOCAL hnsw.ef_search = 120")
            c.exec_driver_sql("SET LOCAL hnsw.iterative_scan = strict_order")
            dense = c.execute(
                text(SEMANTIC), dict(params, vec=json.dumps(vec), model=model())
            )
            ranks["cosine"] = [
                (d, float(score))
                for d, score in dense
                if score >= float(env("MIN_COSINE", "0.42"))
            ]
    for rank in ranks.values():
        for d, _ in rank:
            docs[d["ref"]] = d
    return (
        [],
        docs,
        {
            name: [(d["ref"], float(score)) for d, score in result]
            for name, result in ranks.items()
        },
    )


def fuse(ranks):
    result = {}
    for name, rank in ranks.items():
        seen = set()
        for pos, (ref, score) in enumerate(rank, 1):
            if ref in seen:
                continue
            seen.add(ref)
            row = result.setdefault(ref, {"rrf": 0.0, "channels": {}})
            row["rrf"] += 1 / (60 + pos)
            row["channels"][name] = {"rank": pos, "score": score}
    return result
