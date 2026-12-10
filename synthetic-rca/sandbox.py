"""Disposable PostgreSQL payment fixture and approved backup archive action."""

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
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
OPTIONS = {
    "payment_lock": {"commit": "Release the maintenance lock", "keep_open": "Leave the maintenance transaction open"},
    "payment_lookup": {"reference": "Index the payment reference", "creation": "Index the creation timestamp"},
    "payment_permissions": {"insert": "Grant INSERT to the payment writer", "read_only": "Grant SELECT only"},
    "payment_schema": {"reference_column": "Add the external reference column",
                       "note_column": "Add an unrelated note column"},
}


def validate_action(scenario, option):
    if scenario == "payment_outage" and (option is None or type(option) is int and option in RETENTION):
        return
    if scenario in OPTIONS and (option is None or isinstance(option, str) and option in OPTIONS[scenario]):
        return
    raise ValueError("Unsupported sandbox action")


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
                    "-A", "trust", "--no-sync", "--no-locale", "--encoding=UTF8"],
                   check=True, capture_output=True, timeout=12)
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


def lock_probe(conninfo, blocker):
    with psycopg.connect(**conninfo) as db:
        held = db.execute("""SELECT EXISTS(SELECT 1 FROM pg_locks
            WHERE pid = %s AND relation = 'payment_jobs'::regclass AND granted)""",
                          (blocker.info.backend_pid,)).fetchone()[0]
        db.execute("SET LOCAL lock_timeout = '200ms'")
        try:
            db.execute("UPDATE payment_jobs SET status = 'paid' WHERE id = 1")
            code = "00000"
        except psycopg.errors.LockNotAvailable as error:
            code = error.sqlstate
            db.rollback()
    with psycopg.connect(**conninfo) as db:
        rows = db.execute("SELECT id, status FROM payment_jobs ORDER BY id").fetchall()
    expected = "paid" if code == "00000" else "pending"
    return {"db_code": code, "http_status": 200 if code == "00000" else 503, "lock_held": held,
            "payment_integrity": rows == [(1, expected), (2, "pending")]}


def lock_fixture(conninfo, option):
    with psycopg.connect(**conninfo) as db:
        db.execute("CREATE TABLE payment_jobs (id int PRIMARY KEY, status text NOT NULL)")
        db.execute("INSERT INTO payment_jobs VALUES (1, 'pending'), (2, 'pending')")
    with psycopg.connect(**conninfo) as blocker:
        blocker.execute("SELECT id FROM payment_jobs WHERE id = 1 FOR UPDATE")
        before = lock_probe(conninfo, blocker)
        if option is None:
            return {"signals": [
                ("E1", "PostgreSQL locks", "Maintenance session holds a granted lock on the payment relation", before["lock_held"]),
                ("E2", "Payment write", f"Payment update reached lock timeout (SQLSTATE {before['db_code']})", before["db_code"]),
                ("E3", "Payment probe", f"HTTP {before['http_status']} during the blocking transaction", before["http_status"]),
            ]}
        if option == "commit":
            blocker.commit()
        after = lock_probe(conninfo, blocker)
    return {"before": before, "after": after, "checks": {
        "Blocking transaction reproduced a lock timeout": before["lock_held"] and before["db_code"] == "55P03",
        "Maintenance lock released": not after["lock_held"],
        "Payment update succeeded": after["db_code"] == "00000" and after["http_status"] == 200,
        "Payment rows match expected values": after["payment_integrity"],
    }}


def lookup_probe(db):
    query = "SELECT id FROM payment_lookup WHERE customer_reference = 12345"
    plan = db.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {query}").fetchone()[0][0]["Plan"]
    return {"scan": plan["Node Type"], "rows_filtered": plan.get("Rows Removed by Filter", 0),
            "payment_ids": [row[0] for row in db.execute(query)],
            "row_count": db.execute("SELECT count(*) FROM payment_lookup").fetchone()[0]}


def lookup_fixture(conninfo, option):
    with psycopg.connect(**conninfo) as db:
        db.execute("CREATE TABLE payment_lookup (id int PRIMARY KEY, customer_reference int, created_at int)")
        db.execute("INSERT INTO payment_lookup SELECT n, n, n FROM generate_series(1, 20000) AS n")
        db.execute("ANALYZE payment_lookup")
        before = lookup_probe(db)
        if option is None:
            return {"signals": [
                ("E1", "PostgreSQL query plan", f"Reference lookup uses a {before['scan']}", before["scan"]),
                ("E2", "Query execution", f"{before['rows_filtered']} rows removed by the filter", before["rows_filtered"]),
                ("E3", "Index catalog", "Indexes on payment_lookup: " + ", ".join(
                    row[0] for row in db.execute(
                        "SELECT indexname FROM pg_indexes WHERE tablename = 'payment_lookup' ORDER BY indexname"
                    )), db.execute("""SELECT EXISTS(SELECT 1 FROM pg_indexes WHERE tablename = 'payment_lookup'
                        AND indexdef LIKE '%%(customer_reference)%%')""").fetchone()[0]),
            ]}
        column = "customer_reference" if option == "reference" else "created_at"
        db.execute(sql.SQL("CREATE INDEX payment_lookup_demo_idx ON payment_lookup ({})").format(sql.Identifier(column)))
        db.execute("ANALYZE payment_lookup")
        after = lookup_probe(db)
    return {"before": before, "after": after, "checks": {
        "Initial query performed a sequential scan": before["scan"] == "Seq Scan" and before["rows_filtered"] > 0,
        "Revised query used an index": after["scan"] in ("Index Scan", "Index Only Scan", "Bitmap Heap Scan"),
        "Post-change scan filtered no unrelated rows": after["rows_filtered"] == 0,
        "Lookup and table contents preserved": before["payment_ids"] == after["payment_ids"] == [12345]
        and before["row_count"] == after["row_count"] == 20000,
    }}


def write_probe(conninfo, statement, expected_error, *, restricted=False):
    try:
        with psycopg.connect(**conninfo) as db:
            if restricted:
                db.execute("SET LOCAL ROLE payment_writer")
            db.execute(statement)
    except expected_error as error:
        return {"db_code": error.sqlstate, "http_status": 503}
    return {"db_code": "00000", "http_status": 200}


def permissions_probe(conninfo):
    result = write_probe(conninfo, "INSERT INTO demo_payments VALUES (2, 2500)",
                         psycopg.errors.InsufficientPrivilege, restricted=True)
    with psycopg.connect(**conninfo) as db:
        permissions = db.execute("""SELECT
            has_table_privilege('payment_writer', 'demo_payments', 'INSERT'),
            has_table_privilege('payment_writer', 'demo_payments', 'UPDATE'),
            has_table_privilege('payment_writer', 'demo_payments', 'DELETE')""").fetchone()
        rows = db.execute("SELECT id, amount FROM demo_payments ORDER BY id").fetchall()
    committed = [(2, 2500)] if result["db_code"] == "00000" else []
    return {**result, "insert_granted": permissions[0], "update_granted": permissions[1],
            "delete_granted": permissions[2], "payment_integrity": rows == [(1, 1000), *committed]}


def permissions_fixture(conninfo, option):
    with psycopg.connect(**conninfo) as db:
        db.execute("CREATE ROLE payment_writer NOLOGIN")
        db.execute("CREATE TABLE demo_payments (id int PRIMARY KEY, amount int NOT NULL)")
        db.execute("INSERT INTO demo_payments VALUES (1, 1000)")
    before = permissions_probe(conninfo)
    if option is None:
        return {"signals": [
            ("E1", "PostgreSQL role privileges", "Payment writer has no INSERT privilege", before["insert_granted"]),
            ("E2", "Payment insert", f"PostgreSQL rejected the insert with SQLSTATE {before['db_code']}", before["db_code"]),
            ("E3", "Payment probe", f"HTTP {before['http_status']} using the restricted writer role", before["http_status"]),
        ]}
    with psycopg.connect(**conninfo) as db:
        statement = ("GRANT INSERT ON demo_payments TO payment_writer" if option == "insert"
                     else "GRANT SELECT ON demo_payments TO payment_writer")
        db.execute(statement)
    after = permissions_probe(conninfo)
    return {"before": before, "after": after, "checks": {
        "Baseline insert failed for insufficient privilege": before["db_code"] == "42501",
        "Restricted role can insert a payment": after["insert_granted"] and after["db_code"] == "00000",
        "UPDATE and DELETE remain unavailable to the writer": not after["update_granted"] and not after["delete_granted"],
        "Existing payment and expected new row intact": after["payment_integrity"],
    }}


def schema_probe(conninfo):
    result = write_probe(conninfo, "INSERT INTO demo_payments (id, amount, external_reference) VALUES (2, 2500, 'DEMO-2')",
                         psycopg.errors.UndefinedColumn)
    with psycopg.connect(**conninfo) as db:
        exists = db.execute("""SELECT EXISTS (SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'demo_payments'
            AND column_name = 'external_reference')""").fetchone()[0]
        rows = db.execute("SELECT id, amount FROM demo_payments ORDER BY id").fetchall()
        reference = db.execute("SELECT external_reference FROM demo_payments WHERE id = 2").fetchone() if exists else None
    committed = [(2, 2500)] if result["db_code"] == "00000" else []
    return {**result, "column_present": exists, "reference_saved": reference == ("DEMO-2",),
            "payment_integrity": rows == [(1, 1000), *committed]}


def schema_fixture(conninfo, option):
    with psycopg.connect(**conninfo) as db:
        db.execute("CREATE TABLE demo_payments (id int PRIMARY KEY, amount int NOT NULL)")
        db.execute("INSERT INTO demo_payments VALUES (1, 1000)")
    before = schema_probe(conninfo)
    if option is None:
        return {"signals": [
            ("E1", "Database schema", "The deployed query expects external_reference but the column is absent", before["column_present"]),
            ("E2", "Payment insert", f"The new payment query returned SQLSTATE {before['db_code']}", before["db_code"]),
            ("E3", "Payment probe", f"HTTP {before['http_status']} from the deployed write path", before["http_status"]),
        ]}
    column = "external_reference" if option == "reference_column" else "note"
    with psycopg.connect(**conninfo) as db:
        db.execute(sql.SQL("ALTER TABLE demo_payments ADD COLUMN {} text").format(sql.Identifier(column)))
    after = schema_probe(conninfo)
    return {"before": before, "after": after, "checks": {
        "Baseline reproduced an undefined column error": before["db_code"] == "42703",
        "Schema includes the required column": after["column_present"],
        "The deployed query succeeds and stores the reference": after["db_code"] == "00000" and after["reference_saved"],
        "Existing payment and expected new row intact": after["payment_integrity"],
    }}


FIXTURES = {
    "payment_lock": lock_fixture, "payment_lookup": lookup_fixture,
    "payment_permissions": permissions_fixture, "payment_schema": schema_fixture,
}


def report(days=None, *, scenario="payment_outage"):
    validate_action(scenario, days)
    if scenario == "payment_outage":
        result = run(days)
    else:
        start = perf_counter()
        with TemporaryDirectory(prefix="rca-pg-") as root, postgres(Path(root)) as conninfo:
            result = FIXTURES[scenario](conninfo, days)
        if "checks" in result:
            result.update(passed=all(result["checks"].values()), duration_ms=round((perf_counter() - start) * 1000),
                          logs=["Recreated the incident in a disposable PostgreSQL cluster.",
                                f"Applied the sandbox option: {OPTIONS[scenario][days]}."])
    result["worker_hash"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("option", nargs="?")
    cli.add_argument("--scenario", default="payment_outage")
    args = cli.parse_args()
    option = int(args.option) if args.option is not None and args.scenario == "payment_outage" else args.option
    print(json.dumps(report(option, scenario=args.scenario)))
