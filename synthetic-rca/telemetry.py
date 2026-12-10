"""Deterministic synthetic monitoring episodes. No monitoring clients or credentials."""

import hashlib
import random
from datetime import datetime, timedelta


SYNDROMES = {
    "payment_outage": {"disk_pressure", "io_wait", "disk_full_error", "retention_disabled"},
    "payment_lock": {"lock_waiters", "lock_timeout", "maintenance_open"},
    "payment_lookup": {"slow_lookup", "large_scan", "missing_index"},
    "payment_permissions": {"permission_error", "insert_missing"},
    "payment_schema": {"undefined_column", "schema_mismatch"},
}
GROUPS = {
    "T1": ("Synthetic Zabbix", "Infrastructure alert and payment availability"),
    "T2": ("Synthetic Graylog", "Database and application error log"),
    "T3": ("Synthetic PCP", "Host I/O and database lock-wait metrics"),
    "T4": ("Synthetic Grafana", "Query latency and rows examined"),
    "T5": ("Synthetic configuration snapshot", "Database and deployment settings"),
}
SIGNALS = {
    "disk_pressure": ("T1", "disk_used_pct", 94),
    "io_wait": ("T3", "io_wait_pct", 35),
    "lock_waiters": ("T3", "waiting_sessions", 4),
    "slow_lookup": ("T4", "lookup_p95_ms", 450),
    "large_scan": ("T4", "rows_per_lookup", 4000),
    "disk_full_error": ("T2", "53100", 1),
    "lock_timeout": ("T2", "55P03", 1),
    "permission_error": ("T2", "42501", 1),
    "undefined_column": ("T2", "42703", 1),
    "retention_disabled": ("T5", "retention_disabled", 1),
    "maintenance_open": ("T5", "maintenance_open", 1),
    "missing_index": ("T5", "missing_index", 1),
    "insert_missing": ("T5", "insert_missing", 1),
    "schema_mismatch": ("T5", "schema_mismatch", 1),
}
RANGES = {
    "disk_used_pct": ((43, 81), (96, 100)),
    "io_wait_pct": ((2, 20), (40, 65)),
    "waiting_sessions": ((0, 1), (5, 14)),
    "lookup_p95_ms": ((30, 180), (500, 1100)),
    "rows_per_lookup": ((1, 50), (5000, 20000)),
    "error_rate_pct": ((0, 2), (20, 80)),
}


def episode(label, seed, timestamp, *, noisy=False):
    if label == "missing_evidence":
        return []
    rng = random.Random(seed)
    expected = SYNDROMES.get(label, set())
    flags = {
        key: (rng.random() < (0.88 if key in expected else 0.07) if noisy else key in expected)
        for key in SIGNALS
    }
    errors = {field: rng.randint(1, 8) if flags[key] else 0
              for key, (group, field, _) in SIGNALS.items() if group == "T2"}
    settings = {field: flags[key] for key, (group, field, _) in SIGNALS.items() if group == "T5"}
    end = datetime.fromisoformat(timestamp)
    points = [(end - timedelta(minutes=11 - i)).isoformat() for i in range(12)]
    series = {group: [{"timestamp": t} for t in points] for group in ("T1", "T3", "T4")}
    all_metrics = [(group, field, flags[key]) for key, (group, field, _) in SIGNALS.items() if group in series]
    all_metrics.append(("T1", "error_rate_pct", label not in ("healthy", "payment_lookup")))
    for group, field, active in all_metrics:
        normal, abnormal = RANGES[field]
        for i, point in enumerate(series[group]):
            point[field] = rng.randint(*(abnormal if active and i >= 8 else normal))
    values = {**series, "T2": errors, "T5": settings}
    return [{"id": key, "source": source, "summary": summary, "timestamp": timestamp,
             "value": values[key]} for key, (source, summary) in GROUPS.items()]


def generate_for_alert(alert):
    seed = int.from_bytes(hashlib.sha256(alert["id"].encode()).digest()[:8], "big")
    return episode(alert["scenario"], seed, alert["timestamp"])


def features(evidence):
    values = {record["id"]: record["value"] for record in evidence}
    observed = {}
    for key, (group, field, threshold) in SIGNALS.items():
        value = values.get(group)
        samples = [row[field] for row in value if isinstance(row, dict) and field in row] if isinstance(value, list) else []
        if samples:
            observed[key] = max(samples) >= threshold
        elif isinstance(value, dict) and field in value:
            observed[key] = value[field] >= threshold
    return observed
