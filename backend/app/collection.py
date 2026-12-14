import asyncio
import json
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Literal

import jsonschema
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import AwareDatetime, Field

from mcp_servers.monitor import monitor, tools

from .config import Strict, digest, now
from .database import archive
from .llm import suggest


class Reading(Strict):
    id: str = Field(max_length=120)
    timestamp: AwareDatetime
    host: str
    service: str
    kind: Literal["error", "disk", "cpu", "memory"]
    value: float | str


breakers = {}


async def collect(s):
    a = s["alert_details"]
    ts = datetime.fromisoformat(a["timestamp"])
    window = {
        "start": (ts - timedelta(minutes=15 * s["investigation_attempts"])).isoformat(),
        "end": (ts + timedelta(minutes=1)).isoformat(),
    }
    args = dict(window, host=a["host"], service=a["service"])
    events, errors, audit = [], [], []
    async with create_connected_server_and_client_session(
        monitor(a, s["tenant_id"])
    ) as session:
        schemas = {
            t.name: t.inputSchema
            for t in (await session.list_tools()).tools
            if t.name in tools
        }
        advice = await asyncio.to_thread(
            suggest,
            "Select tools as tools (array of names) and minutes (integer 6 to 15).",
            {
                "alert": {k: v for k, v in a.items() if k != "fixture"},
                "available": schemas,
                "last_observations": [x["metric_name"] for x in s.get("evidence", [])][
                    :20
                ],
                "missing": s.get("evidence_errors", []),
            },
        )
        minutes = advice.get("minutes")
        if (
            type(minutes) == int
            and 6 <= minutes <= 15
            and s["investigation_attempts"] == 1
        ):
            args["start"] = window["start"] = (
                ts - timedelta(minutes=minutes)
            ).isoformat()
        proposals = advice.get("tools")
        requested = (
            [x for x in proposals if isinstance(x, str) and x in schemas]
            if isinstance(proposals, list)
            else []
        )
        summary = a["summary"].lower()
        kinds = {e["metric_name"] for e in s.get("evidence", [])}
        if s["investigation_attempts"] > 1:
            focus = [
                name
                for name, metric in [
                    ("get_error_logs", "error"),
                    ("get_cpu_usage", "cpu"),
                    ("get_disk_usage", "disk"),
                ]
                if metric not in kinds
            ]
            focus += ["get_error_logs", "get_disk_usage"]
        elif re.search(r"cpu|processor|memory", summary):
            focus = ["get_cpu_usage", "get_error_logs"]
        else:
            focus = list(schemas)
        selected = list(
            dict.fromkeys(requested + ["get_error_logs"] if requested else focus)
        )
        selected = [name for name in selected if name in schemas]
        if not a.get("fixture"):
            from .management import registry

            routes = registry(s["tenant_id"])
            selected = [
                name
                for name in selected
                if a["host"] in routes.get(tools[name], {}).get("hosts", {})
            ]
            if not selected:
                errors.append("No authorized monitoring tools")
        for name in selected:
            jsonschema.validate(args, schemas[name])
            key = s["tenant_id"], name, a["host"], a.get("fixture")
            if breakers.get(key, 0) > time.monotonic():
                errors.append(name + " circuit open")
                continue
            for attempt in range(2):
                entry = {
                    "origin": "synthetic" if a.get("fixture") else "live",
                    "tool": name,
                    "arguments": args,
                    "at": now(),
                    "attempt": attempt + 1,
                    "status": "failed",
                }
                audit.append(entry)
                started = time.perf_counter()
                try:
                    async with asyncio.timeout(8):
                        res = await session.call_tool(name, args)
                    if res.isError:
                        raise ValueError()
                    raw = (res.structuredContent or json.loads(res.content[0].text))[
                        "records"
                    ]
                    if len(raw) > 100:
                        raise ValueError()
                    batch = []
                    for item in raw:
                        r = Reading.model_validate(item)
                        if (r.host, r.service) != (
                            a["host"],
                            a["service"],
                        ) or not datetime.fromisoformat(
                            args["start"]
                        ) <= r.timestamp <= datetime.fromisoformat(args["end"]):
                            raise ValueError()
                        if r.kind == "error":
                            if name != "get_error_logs" or not isinstance(r.value, str):
                                raise ValueError()
                            value = re.sub(
                                r"(?i)(password|token|secret|authorization)\s*[:=].*",
                                r"\1=[redacted]",
                                r.value,
                            )[:300]
                        else:
                            if not (
                                r.kind == "memory" and name == "get_cpu_usage"
                            ) and r.kind != {
                                "get_disk_usage": "disk",
                                "query_datasource": "disk",
                                "get_cpu_usage": "cpu",
                            }.get(name):
                                raise ValueError()
                            value = float(r.value)
                            if not 0 <= value <= 100:
                                raise ValueError()
                        source = tools[name]
                        eid = (
                            "E-"
                            + digest(
                                [
                                    s["incident_id"],
                                    source,
                                    r.id,
                                    r.timestamp.isoformat(),
                                    value,
                                ]
                            )[:14]
                        )
                        batch.append(
                            {
                                "evidence_id": eid,
                                "incident_id": s["incident_id"],
                                "tenant_id": s["tenant_id"],
                                "source": source,
                                "origin": entry["origin"],
                                "lineage": "zabbix" if source == "grafana" else source,
                                "source_record_id": r.id,
                                "tool_name": name,
                                "host_id": r.host.lower(),
                                "service": r.service.lower(),
                                "timestamp": r.timestamp.astimezone(UTC).isoformat(),
                                "original_timestamp": item["timestamp"],
                                "collected_at": now(),
                                "metric_name": r.kind,
                                "evidence_type": "log"
                                if r.kind == "error"
                                else "metric",
                                "value": value,
                                "unit": "" if r.kind == "error" else "%",
                                "finding": str(value)
                                if r.kind == "error"
                                else f"{r.kind.upper()} {value:g}%",
                            }
                        )
                    ref = archive(
                        s, [dict(x, value=y["value"]) for x, y in zip(raw, batch)]
                    )
                    events.extend(dict(x, raw_data_reference=ref) for x in batch)
                    entry.update(status="ok", count=len(batch))
                    break
                except Exception as exc:  # noqa: BLE001 - isolate failures at the external tool boundary
                    entry["error"] = type(exc).__name__
                    if attempt:
                        errors.append(name + " unavailable")
                        breakers[key] = time.monotonic() + 30
                finally:
                    entry["latency_ms"] = round(
                        (time.perf_counter() - started) * 1000, 3
                    )
    return {
        "investigation_plan": selected,
        "investigation_window": window,
        "evidence": events,
        "evidence_errors": errors,
        "tool_logs": audit,
    }
