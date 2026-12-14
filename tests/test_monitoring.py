import asyncio
import json

import httpx
import pytest

from backend.app.analysis import reason
from backend.app.config import now
from mcp_servers.native import read


@pytest.mark.parametrize("source", ["graylog", "zabbix"])
def test_read_contract(source, monkeypatch):
    monkeypatch.setenv("TEST_READ_ONLY", "test")
    stamp = now()

    def respond(request):
        body = json.loads(request.content)
        assert request.method == "POST" and body.get("limit", 50) <= 100
        if source == "zabbix":
            assert body["method"] == "history.get" and body["params"]["itemids"] == [
                "32"
            ]
            return httpx.Response(
                200,
                json={
                    "result": [
                        {
                            "itemid": "32",
                            "clock": body["params"]["time_till"],
                            "value": "100",
                        }
                    ]
                },
            )
        assert body["query"] == 'source:"host" AND service:"ledger"'
        return httpx.Response(
            200,
            json={
                "schema": [{"field": f} for f in body["fields"]],
                "datarows": [[stamp, "host", "ledger", "SQLITE_FULL"]],
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
            route = {
                "url": "https://monitor.invalid",
                "token_env": "TEST_READ_ONLY",
                "hosts": {"host": {"disk_item": "32"}},
            }
            result = await read(c, source, route, "host", "ledger", stamp, stamp)
            assert result["records"][0]["value"] in (100, "SQLITE_FULL")

    asyncio.run(run())


def test_grafana_and_history_cannot_prove_cause(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "rules")
    stamp = now()
    result = reason(
        {
            "alert_details": {
                "summary": "Failed write",
                "timestamp": stamp,
                "severity": "high",
                "service": "ledger",
            },
            "historical_context": [{"text": "Storage full"}],
            "incident_timeline": ["log", "panel"],
            "evidence": [
                {
                    "timestamp": stamp,
                    "evidence_id": "log",
                    "source": "graylog",
                    "value": "SQLITE_FULL",
                },
                {
                    "timestamp": stamp,
                    "evidence_id": "panel",
                    "source": "grafana",
                    "value": 100,
                },
            ],
        }
    )
    assert not result["evidence_verification"]["sufficient"]


@pytest.mark.parametrize("source", ["pcp", "grafana"])
def test_native_read_only(source, monkeypatch):
    from datetime import datetime

    monkeypatch.setenv("LAB_ONLY", "mock")
    stamp = now()
    seconds = datetime.fromisoformat(stamp).timestamp()

    def response(request):
        assert request.headers["Authorization"] == "Bearer mock"
        if source == "pcp":
            assert (
                request.method == "GET" and request.url.params["names"] == "lab.cpu.pct"
            )
            return httpx.Response(
                200,
                json={
                    "context": 7,
                    "timestamp": seconds,
                    "values": [{"name": "lab.cpu.pct", "instances": [{"value": 32}]}],
                },
            )
        assert (
            json.loads(request.content)["queries"][0]["expr"]
            == 'disk_used_pct{host="lab"}'
        )
        return httpx.Response(
            200,
            json={
                "results": {
                    "A": {"frames": [{"data": {"values": [[seconds * 1000], [32]]}}]}
                }
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            route = {
                "token_env": "LAB_ONLY",
                "url": "https://example.invalid",
                "hosts": {
                    "lab": {
                        "cpu_percent_metric": "lab.cpu.pct",
                        "context": 7,
                        "uid": "test",
                        "disk_expression": 'disk_used_pct{host="lab"}',
                    }
                },
            }
            result = await read(client, source, route, "lab", "ledger", stamp, stamp)
            assert result["records"][0]["value"] == 32
            with pytest.raises(ValueError):
                await read(client, source, route, "other", "ledger", stamp, stamp)

    asyncio.run(run())
