"""The same fixed fixture runs in preview and in the disposable sandbox."""

import json
import sqlite3
import sys
import time

import pytest


def measure(pages):
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA page_size=4096")
    db.execute("CREATE TABLE events(payload BLOB)")
    db.execute("INSERT INTO events VALUES ('preserve')")
    db.commit()

    def probe(limit):
        db.execute(f"PRAGMA max_page_count={limit}")
        start = time.perf_counter()
        try:
            db.execute("INSERT INTO events VALUES (zeroblob(65536))")
            db.commit()
            result = "ok"
        except sqlite3.Error as exc:
            result = exc.sqlite_errorname
            db.rollback()
        return {
            "write": result,
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 4),
            "used": db.execute("PRAGMA page_count").fetchone()[0],
            "limit": db.execute("PRAGMA max_page_count").fetchone()[0],
        }

    before = probe(4)
    after = probe(pages)
    checks = {
        "reproduction": before["write"] == "SQLITE_FULL",
        "write": after["write"] == "ok",
        "read": db.execute(
            "SELECT count(*) FROM events WHERE length(payload)=65536"
        ).fetchone()[0]
        == 1,
        "integrity": db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        and db.execute("SELECT payload FROM events LIMIT 1").fetchone()[0]
        == "preserve",
        "headroom": after["used"] < after["limit"] * 0.8,
        "configuration": after["limit"] == pages,
        "isolated_db": db.execute("PRAGMA database_list").fetchone()[2] == "",
    }
    db.close()
    return {
        "baseline_metrics": before,
        "post_remediation_metrics": after,
        "tests": checks,
    }


def test_fixture(check):
    assert report["tests"][check]


if __name__ == "__main__":
    pages = int(sys.argv.pop())
    assert 4 <= pages <= 256
    report = measure(pages)
    test_fixture = pytest.mark.parametrize("check", list(report["tests"]))(test_fixture)

    class Suite:
        def pytest_generate_tests(self, metafunc):
            if "check" in metafunc.fixturenames:
                metafunc.parametrize("check", list(report["tests"]))

        def pytest_collection_modifyitems(self, items):
            for item in items:
                item.module.report = report

    del test_fixture.pytestmark
    code = pytest.main([__file__, "-q", "-p", "no:cacheprovider"], plugins=[Suite()])
    print(json.dumps(report))
    sys.exit(code)
