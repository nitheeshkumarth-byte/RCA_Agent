"""Disposable PostgreSQL payment fixture and approved backup archive action."""

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import psycopg
from psycopg import sql

VOLUME = Path("/lab-storage")
MIB = 1_048_576
SEED = [101, 102, 103]
AGES = (6, 12, 19, 27)
RETENTION = (7, 14, 30)


def storage():
    stat = os.statvfs(VOLUME)
    return stat.f_blocks * stat.f_frsize, stat.f_bavail * stat.f_frsize, stat.f_frsize


def verify_volume():
    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    isolated = any(
        mount.split()[4] == str(VOLUME) and mount.partition(" - ")[2].startswith("tmpfs ")
        for mount in mounts
    )
    if not isolated or not 8 * MIB <= storage()[0] <= 32 * MIB:
        raise RuntimeError("A dedicated, capacity-limited /lab-storage tmpfs is required.")


@contextmanager
def postgres(workspace):
    binaries = Path(os.environ.get("PG_BIN", "/usr/lib/postgresql/17/bin"))
    data = workspace / "pgdata"
    ctl = [str(binaries / "pg_ctl"), "-D", str(data), "-w", "-t", "10"]
    subprocess.run([str(binaries / "initdb"), "-D", str(data), "-U", "fixture",
                    "-A", "trust", "--no-sync", "--no-locale"], check=True, capture_output=True, timeout=12)
    options = ["-h", "", "-k", str(workspace), "-c", "unix_socket_permissions=0700",
               "-c", "shared_buffers=8MB", "-c", "max_connections=8", "-c", "statement_timeout=4000"]
    try:
        subprocess.run([*ctl, "-l", str(workspace / "postgres.log"), "-o", shlex.join(options), "start"],
                       check=True, capture_output=True, timeout=12)
        yield {"host": str(workspace), "dbname": "postgres", "user": "fixture", "connect_timeout": 3}
    finally:
        if (data / "postmaster.pid").exists():
            subprocess.run([*ctl, "-m", "immediate", "stop"], check=True, capture_output=True, timeout=12)


def initialize(conninfo, tablespace):
    tablespace.mkdir()
    with psycopg.connect(**conninfo, autocommit=True) as db:
        db.execute(sql.SQL("CREATE TABLESPACE payment_storage LOCATION {}").format(sql.Literal(str(tablespace))))
        db.execute("""CREATE TABLE payments (
            id integer PRIMARY KEY, payload bytea NOT NULL
        ) TABLESPACE payment_storage""")
        db.execute("ALTER TABLE payments ALTER COLUMN payload SET STORAGE PLAIN")
        db.execute("INSERT INTO payments SELECT unnest(%s::integer[]), decode('01', 'hex')", (SEED,))
        db.execute("CHECKPOINT")


def fill_volume(active):
    _, available, block = storage()
    blocks = available // block
    allocation = [blocks * share // 100 for share in (20, 20, 26)]
    allocation.append(blocks - sum(allocation))
    backups = []
    for age, count in zip(AGES, allocation, strict=True):
        path = active / f"backup-{age:02d}d.bin"
        remaining = count * block
        backups.append({"id": path.name, "age_days": age, "bytes": remaining})
        payload = bytes([age]) * MIB
        with path.open("wb") as file:
            while remaining:
                chunk = payload[:min(remaining, len(payload))]
                file.write(chunk)
                remaining -= len(chunk)
    return backups


def fingerprint(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def payment_api(conninfo):
    try:
        with psycopg.connect(**conninfo) as db:
            db.execute("""INSERT INTO payments
                SELECT id, decode(repeat('a5', 1024), 'hex')
                FROM generate_series(1000, 1767) AS id""")
    except psycopg.errors.DiskFull as error:
        return {"http_status": 503, "db_code": error.sqlstate, "db_write": False}
    return {"http_status": 200, "db_code": "00000", "db_write": True}


def probe(conninfo, active, archive, expected):
    payment = payment_api(conninfo)
    capacity, available, _ = storage()
    with psycopg.connect(**conninfo) as db:
        seed_rows = db.execute("SELECT id, payload FROM payments WHERE id < 1000 ORDER BY id").fetchall()
        writes = db.execute("SELECT count(*) FROM payments WHERE id >= 1000").fetchone()[0]
    files = [*active.iterdir(), *archive.iterdir()]
    return {
        **payment,
        "disk_percent": round(100 * (capacity - available) / capacity, 1),
        "bytes_used": capacity - available,
        "payment_integrity": seed_rows == [(id, b"\x01") for id in SEED]
                             and writes == (768 if payment["db_write"] else 0),
        "backup_integrity": len(files) == len(expected)
                            and {path.name: fingerprint(path) for path in files} == expected,
    }


def archive_backups(days, active, archive, backups, expected):
    moved = []
    for backup in backups:
        if backup["age_days"] >= days:
            name = backup["id"]
            target = archive / name
            shutil.copyfile(active / name, target)
            if fingerprint(target) != expected[name]:
                raise OSError("Archive verification failed.")
            (active / name).unlink()
            moved.append(name)
    return moved


def run(days=None):
    if days is not None and (type(days) is not int or days not in RETENTION):
        raise ValueError("Unsupported retention")
    verify_volume()
    start = perf_counter()
    with TemporaryDirectory(prefix="rca-pg-") as root, TemporaryDirectory(dir=VOLUME) as limited:
        workspace, limited = Path(root), Path(limited)
        active, archive = limited / "active", workspace / "archive"
        active.mkdir()
        archive.mkdir()
        with postgres(workspace) as conninfo:
            initialize(conninfo, limited / "relations")
            backups = fill_volume(active)
            expected = {path.name: fingerprint(path) for path in active.iterdir()}
            before = probe(conninfo, active, archive, expected)
            if days is None:
                return {"before": before, "backups": backups, "quota_bytes": storage()[0],
                        "retention_enabled": False}
            moved = archive_backups(days, active, archive, backups, expected)
            # The fixture has no recurring scheduler. This is the tested configuration artifact.
            retention = workspace / "retention.json"
            retention.write_text(json.dumps({"enabled": True, "days": days}), encoding="utf-8")
            after = probe(conninfo, active, archive, expected)
            checks = {
                "Fixture reproduced PostgreSQL disk full": before["db_code"] == "53100",
                "Disk usage at or below 80%": after["disk_percent"] <= 80,
                "Database write committed": after["db_write"],
                "Payment probe returned HTTP 200": after["http_status"] == 200,
                "Seed payments intact": after["payment_integrity"],
                "Backup hashes and inventory preserved": after["backup_integrity"],
                "Retention configuration saved": json.loads(retention.read_text(encoding="utf-8"))
                                                    == {"enabled": True, "days": days},
            }
            return {"before": before, "after": after, "checks": checks, "files": moved,
                    "passed": all(checks.values()), "duration_ms": round((perf_counter() - start) * 1000),
                    "logs": ["Started a disposable PostgreSQL cluster and filled its dedicated tablespace volume.",
                             f"Baseline PostgreSQL SQLSTATE: {before['db_code']}.",
                             f"Archived and checksum-verified {len(moved)} backup files.",
                             f"Post-check payment probe HTTP {after['http_status']}."]}


def report(days=None):
    result = run(days)
    result["worker_hash"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return result


if __name__ == "__main__":
    retention = int(sys.argv[1]) if len(sys.argv) == 2 else None
    print(json.dumps(report(retention)))
