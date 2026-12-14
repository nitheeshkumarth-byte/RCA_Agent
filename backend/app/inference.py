"""Local Ollama or remote inference adapters. A model change requires reindexing."""

import json
from functools import lru_cache
from pathlib import Path

import httpx
import numpy as np
from redis import Redis, RedisError

from .config import db, digest, env


def model():
    return env("EMBEDDING_MODEL", "bge-m3")


def provider():
    return env("EMBEDDING_PROVIDER") or (
        "tei" if env("BGE_URL") else "ollama" if db.startswith("postgresql") else "off"
    )


def api(name, path, payload, method="POST"):
    return (
        httpx.request(method, env(name).rstrip("/") + path, json=payload, timeout=30)
        .raise_for_status()
        .json()
    )


def checked(vector):
    x = np.asarray(vector, dtype=np.float32)
    if x.shape != (1024,) or not np.isfinite(x).all() or not np.linalg.norm(x) > 0:
        raise ValueError("Expected 1024 finite, nonzero embedding dimensions")
    return x.tolist()


def embed(text, tenant):
    key = "rca:embedding:" + digest(
        [tenant, provider(), model(), env("BGE_URL"), env("OLLAMA_URL"), text]
    )
    cache = (
        Redis.from_url(env("REDIS_URL"), socket_timeout=1, socket_connect_timeout=1)
        if env("REDIS_URL")
        else None
    )
    if cache:
        try:
            if data := cache.get(key):
                return checked(json.loads(data))
        except (ValueError, RedisError):
            cache = None
    if provider() == "tei":
        vector = api("BGE_URL", "/embed", {"inputs": [text]})[0]
    elif provider() == "ollama":
        vector = (
            httpx.post(
                env("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/embed",
                json={"model": model(), "input": text},
                timeout=90,
            )
            .raise_for_status()
            .json()["embeddings"][0]
        )
    else:
        raise ValueError("Missing embedding provider")
    vector = checked(vector)
    if cache:
        try:
            cache.setex(key, 900, json.dumps(vector))
        except RedisError:
            pass
    return vector


@lru_cache(maxsize=1)
def load_cross_encoder(folder):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(Path(folder) / "tokenizer.json"))
    tok.enable_padding()
    tok.enable_truncation(max_length=512)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(
        str(Path(folder) / "model_quantized.onnx"),
        options,
        providers=["CPUExecutionProvider"],
    )
    return tok, session


def rerank(query, docs):
    if env("RERANK_URL"):
        order = api("RERANK_URL", "/rerank", {"query": query, "texts": docs})
    elif folder := env("RERANK_DIR"):
        tokenizer, session = load_cross_encoder(folder)
        pairs = tokenizer.encode_batch([(query, doc) for doc in docs])
        fields = {
            "input_ids": "ids",
            "attention_mask": "attention_mask",
            "token_type_ids": "type_ids",
        }
        inputs = {
            x.name: np.asarray(
                [getattr(pair, fields[x.name]) for pair in pairs], dtype=np.int64
            )
            for x in session.get_inputs()
        }
        logits = session.run(None, inputs)[0].reshape(-1)
        order = [
            {"index": i, "score": float(1 / (1 + np.exp(-np.clip(z, -50, 50))))}
            for i, z in enumerate(logits)
        ]
    else:
        return None
    if sorted(x["index"] for x in order) != list(range(len(docs))) or not all(
        np.isfinite(x["score"]) for x in order
    ):
        raise ValueError("Invalid cross-encoder response")
    return sorted(order, key=lambda x: x["score"], reverse=True)
