"""Fixed payment outage fixture and archive runbook. Runs in a fresh worker."""

import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from time import perf_counter
from wsgiref.util import setup_testing_defaults

PAGE = 4096
QUOTA = 256 * PAGE
SEED = [101, 102, 103]
BACKUPS = {6: 48, 12: 52, 19: 70, 27: 84}
RETENTION = (7, 14, 30)


def connect():
    return closing(sqlite3.connect("payments.sqlite3"))


def fixture():
    Path("active").mkdir()
    Path("archive").mkdir()
    with connect() as db, db:
        db.execute("CREATE TABLE payments (id INTEGER PRIMARY KEY, payload BLOB NOT NULL)")
        db.executemany("INSERT INTO payments VALUES (?, x'01')", [(item,) for item in SEED])
    for days, pages in BACKUPS.items():
        Path(f"active/backup-{days:02d}d.bin").write_bytes(bytes([days]) * pages * PAGE)
    Path("retention.json").write_text('{"enabled": false}', encoding="utf-8")


def inventory():
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in ("active", "archive") for path in Path(folder).iterdir()
    }


def active_bytes():
    return sum(path.stat().st_size for path in Path("active").iterdir())


def payment_api(environ, start_response):
    """Minimal sandbox payment API exercised through the real WSGI interface."""
    if (environ["REQUEST_METHOD"], environ["PATH_INFO"]) != ("POST", "/payments"):
        start_response("404 Not Found", [("Content-Type", "application/json")])
        return [b'{"error":"unknown route"}']
    try:
        with connect() as db, db:
            pages = (QUOTA - active_bytes()) // PAGE
            db.execute(f"PRAGMA max_page_count = {pages}")
            db.execute("INSERT INTO payments VALUES (?, zeroblob(?))", (999, PAGE * 16))
            db.execute("DELETE FROM payments WHERE id = ?", (999,))
    except sqlite3.OperationalError as exc:
        if exc.sqlite_errorcode != sqlite3.SQLITE_FULL:
            raise
        start_response("503 Service Unavailable", [("Content-Type", "application/json")])
        return [b'{"code":"SQLITE_FULL","write":"failed"}']
    start_response("200 OK", [("Content-Type", "application/json")])
    return [b'{"code":"ok","write":"passed"}']


def probe(expected):
    environ = {}
    setup_testing_defaults(environ)
    environ.update(REQUEST_METHOD="POST", PATH_INFO="/payments")
    status = []
    payload = json.loads(b"".join(payment_api(environ, lambda value, _: status.append(value))))
    used = Path("payments.sqlite3").stat().st_size + active_bytes()
    with connect() as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        seed = db.execute("SELECT id FROM payments ORDER BY id").fetchall()
    return {
        "disk_percent": round(100 * used / QUOTA, 1),
        "bytes_used": used,
        "http_status": int(status[0].split()[0]),
        "db_code": payload["code"],
        "db_write": payload["write"] == "passed",
        "payment_integrity": integrity and seed == [(item,) for item in SEED],
        "backup_integrity": inventory() == expected and
        sum(len(list(Path(folder).iterdir())) for folder in ("active", "archive")) == len(expected),
    }


def archive_backups(days):
    if type(days) is not int or days not in RETENTION:
        raise ValueError("Unsupported retention")
    moved = []
    for age in BACKUPS:
        name = f"backup-{age:02d}d.bin"
        if age >= days:
            source = Path("active", name)
            target = Path("archive", name)
            if not source.is_file() or target.exists():
                raise ValueError("Unexpected backup inventory")
            source.rename(target)
            moved.append(name)
    Path("retention.json").write_text(
        json.dumps({"enabled": True, "days": days}), encoding="utf-8"
    )
    return moved


def run(days=None):
    start = perf_counter()
    fixture()
    expected = inventory()
    before = probe(expected)
    backups = [
        {"id": f"backup-{age:02d}d.bin", "age_days": age, "bytes": pages * PAGE}
        for age, pages in BACKUPS.items()
    ]
    if days is None:
        return {"before": before, "backups": backups, "quota_bytes": QUOTA,
                "retention_enabled": False}
    moved = archive_backups(days)
    after = probe(expected)
    checks = {
        "Fixture reproduced storage exhaustion": before["db_code"] == "SQLITE_FULL",
        "Disk usage at or below 80%": after["disk_percent"] <= 80,
        "Database write passed": after["db_write"],
        "Payment endpoint returned HTTP 200": after["http_status"] == 200,
        "Seed payment records intact": after["payment_integrity"],
        "Backup hashes and inventory preserved": after["backup_integrity"],
        "Retention configuration saved": json.loads(
            Path("retention.json").read_text(encoding="utf-8")
        ) == {"enabled": True, "days": days},
    }
    return {"before": before, "after": after, "checks": checks, "files": moved,
            "passed": all(checks.values()), "duration_ms": round((perf_counter() - start) * 1000),
            "logs": ["Fresh fixture created.", f"Baseline SQLite result: {before['db_code']}.",
                     f"Archived {len(moved)} backup files.", f"Post-check HTTP {after['http_status']}."]}


if __name__ == "__main__":
    # The parent process sets cwd to an empty temporary directory.
    if os.listdir():
        raise SystemExit("The worker requires an empty directory.")
    retention = int(sys.argv[1]) if len(sys.argv) == 2 else None
    report = run(retention)
    report["worker_hash"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    print(json.dumps(report))
