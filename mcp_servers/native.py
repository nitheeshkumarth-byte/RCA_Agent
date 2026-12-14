"""Fixed read queries only. Endpoints, item IDs and credentials are operator-owned."""

import json
from datetime import UTC, datetime

import httpx

from backend.app.config import digest, env


async def read(client, source, route, host, service, start, end):
    token = env(route["token_env"])
    if not token or not route["url"].startswith("https://"):
        raise ValueError("Monitor configuration")

    def epoch(value):
        return int(datetime.fromisoformat(value).timestamp())

    headers = {"Accept": "application/json"}
    auth = None
    params = None
    if host not in route["hosts"]:
        raise ValueError("Host denied")
    if source == "zabbix":
        item = str(route["hosts"][host]["disk_item"])
        headers["Authorization"] = "Bearer " + token
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "history.get",
            "params": {
                "history": 0,
                "itemids": [item],
                "time_from": epoch(start),
                "time_till": epoch(end),
                "sortfield": "clock",
                "sortorder": "DESC",
                "limit": 100,
            },
        }
    elif source == "graylog":
        headers["X-Requested-By"] = "rca"
        auth = httpx.BasicAuth(token, "token")
        payload = {
            "query": f'source:"{host}" AND service:"{service}"',
            "fields": ["timestamp", "source", "service", "message"],
            "timerange": {"type": "absolute", "from": start, "to": end},
            "limit": 50,
        }
    elif source == "pcp":
        binding = route["hosts"][host]
        headers["Authorization"] = "Bearer " + token
        params = {"names": binding["cpu_percent_metric"], "context": binding["context"]}
        payload = None
    elif source == "grafana":
        binding = route["hosts"][host]
        headers["Authorization"] = "Bearer " + token
        payload = {
            "from": str(epoch(start) * 1000),
            "to": str(epoch(end) * 1000),
            "queries": [
                {
                    "refId": "A",
                    "datasource": {"uid": binding["uid"], "type": "prometheus"},
                    "expr": binding["disk_expression"],
                    "maxDataPoints": 100,
                    "intervalMs": 30000,
                    "format": "time_series",
                }
            ],
        }
    else:
        raise ValueError("Unsupported native adapter")
    async with client.stream(
        "GET" if params else "POST",
        route["url"],
        headers=headers,
        auth=auth,
        json=payload,
        params=params,
    ) as response:
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > 64000:
                raise ValueError("Oversize")
        result = json.loads(data)
    records = []
    if source == "zabbix":
        for r in result["result"]:
            if str(r["itemid"]) != item:
                raise ValueError("Unexpected item")
            records.append(
                {
                    "id": f"{item}-{r['clock']}-{r.get('ns', '0')}",
                    "timestamp": datetime.fromtimestamp(
                        int(r["clock"]), UTC
                    ).isoformat(),
                    "host": host,
                    "service": service,
                    "kind": "disk",
                    "value": float(r["value"]),
                }
            )
    elif source == "pcp":
        stamp = result["timestamp"]
        if isinstance(stamp, dict):
            stamp = stamp["sec"] + stamp.get("us", 0) / 1e6
        if str(result["context"]) != str(binding["context"]):
            raise ValueError("Context mismatch")
        for metric in result["values"]:
            if (
                metric["name"] != binding["cpu_percent_metric"]
                or len(metric["instances"]) != 1
            ):
                raise ValueError("Unexpected PCP metric")
            records.append(
                {
                    "id": digest(metric) + str(stamp),
                    "timestamp": datetime.fromtimestamp(float(stamp), UTC).isoformat(),
                    "host": host,
                    "service": service,
                    "kind": "cpu",
                    "value": float(metric["instances"][0]["value"]),
                }
            )
    elif source == "grafana":
        frames = result["results"]["A"]["frames"]
        if len(frames) != 1:
            raise ValueError("Expected one scoped series")
        times, values = frames[0]["data"]["values"]
        for stamp, value in zip(times, values, strict=True):
            if value is None:
                continue
            records.append(
                {
                    "id": digest([host, binding["uid"], stamp]),
                    "timestamp": datetime.fromtimestamp(stamp / 1000, UTC).isoformat(),
                    "host": host,
                    "service": service,
                    "kind": "disk",
                    "value": float(value),
                }
            )
    else:
        fields = [x["field"] for x in result["schema"]]
        for values in result["datarows"]:
            row = dict(zip(fields, values, strict=True))
            if row["source"] != host or row["service"] != service:
                raise ValueError("Unexpected origin")
            records.append(
                {
                    "id": digest(row),
                    "timestamp": row["timestamp"],
                    "host": host,
                    "service": service,
                    "kind": "error",
                    "value": row["message"],
                }
            )
    return {"records": records}
