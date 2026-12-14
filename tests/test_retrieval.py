import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.config import uid
from backend.app.llm import suggest
from backend.app.main import app, identity, local
from backend.app.rag import retrieval
from backend.app.retrievers import fuse


def test_fusion():
    scores = fuse(
        {"keyword": [("one", 5), ("two", 4)], "cosine": [("two", 0.8), ("two", 0.7)]}
    )
    assert scores["two"]["rrf"] == pytest.approx(1 / 61 + 1 / 62)
    assert scores["one"]["rrf"] < scores["two"]["rrf"]


def test_document_security_and_rewrite(monkeypatch):
    with TestClient(app) as client:
        try:
            unique = uid().replace("-", "")

            def as_user(actor):
                app.dependency_overrides[identity] = lambda: (local, actor, ["admin"])

            as_user("alice")
            doc = {
                "title": "Private procedure",
                "text": unique + " token=do-not-copy",
                "source": "incident-" + unique,
                "approved": True,
                "readers": ["alice"],
                "kind": "incident",
                "evidence_references": ["OBS-7"],
            }
            r = client.post("/api/knowledge", json=doc)
            assert r.status_code == 200 and r.json()["chunks"] == 1
            hit = client.get("/api/knowledge", params={"q": doc["source"]}).json()
            assert hit["strategy"] == "metadata" and hit["hits"][0][
                "evidence_references"
            ] == ["OBS-7"]
            assert "do-not-copy" not in str(hit)
            identifier = next(
                d["id"]
                for d in client.get("/api/knowledge/documents").json()
                if d["source"] == doc["source"]
            )
            as_user("bob")
            assert not client.get("/api/knowledge", params={"q": unique}).json()["hits"]
            assert not client.get("/api/knowledge", params={"q": doc["source"]}).json()[
                "hits"
            ]
            assert (
                client.post(
                    "/api/knowledge/documents/" + identifier + "/reindex"
                ).status_code
                == 404
            )
            assert unique not in client.get("/api/knowledge/documents").text
            assert not retrieval.invoke({"tenant": local, "query": unique})["hits"]
            monkeypatch.setattr(
                "backend.app.rag.suggest", lambda *args: {"query": "SQLITE_FULL"}
            )
            result = retrieval.invoke({"tenant": local, "query": "nonsenseunclear"})
            assert result["tries"] == 2 and result["trace"][1]["query"] == "SQLITE_FULL"
        finally:
            app.dependency_overrides.clear()


def test_model_failure(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "ollama")

    def failed(*args, **kwargs):
        raise httpx.ReadTimeout("test")

    monkeypatch.setattr(httpx, "post", failed)
    assert suggest("critique", {})["veto"]
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **k: httpx.Response(
            200,
            request=httpx.Request("GET", "http://example.invalid"),
            json={"choices": [{"message": {"content": "[]"}}]},
        ),
    )
    assert suggest("critique", {})["veto"]


def test_scope_controls(monkeypatch):
    import json

    monkeypatch.setenv(
        "MONITORS",
        json.dumps(
            {
                local: {
                    "zabbix": {
                        "hosts": ["lab"],
                        "token_env": "DUMMY",
                        "url": "https://example.invalid",
                    }
                }
            }
        ),
    )
    monkeypatch.setenv("DUMMY", "not-for-display")
    with TestClient(app) as c:
        assert "not-for-display" not in c.get("/api/integrations").text
        assert (
            c.post(
                "/api/integrations/zabbix", json={"hosts": ["other"], "enabled": True}
            ).status_code
            == 403
        )
        assert (
            c.post(
                "/api/integrations/zabbix", json={"hosts": [], "enabled": False}
            ).status_code
            == 200
        )
        assert not c.get("/api/integrations").json()["services"][0]["hosts"]
