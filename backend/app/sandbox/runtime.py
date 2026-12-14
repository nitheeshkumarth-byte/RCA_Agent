import json
import subprocess
import time

import httpx

from backend.app.config import demo, digest, env
from sandbox_templates.database_storage_failure.test_storage import measure


def plan(i, v, pages):
    if type(pages) != int or not 4 <= pages <= 256:
        raise ValueError("Invalid quota")
    return {
        "incident_id": i,
        "id": f"{i}-v{v}",
        "version": v,
        "root_cause": "H1",
        "environment": "synthetic",
        "pages": pages,
        "patch": f"PRAGMA max_page_count={pages};",
        "steps": [
            "Reproduce a failed 64 KiB write",
            "Increase the in-memory SQLite page ceiling",
            "Retry and read back the record",
        ],
        "permissions": "Fixture connection only",
        "risk": "Increased memory consumption",
        "precondition": "SQLITE_FULL at four pages",
        "rollback": "Discard the isolated database",
        "expected": "Write succeeds with at least 20% headroom",
        "integrity": "Original row and integrity check must survive",
    }


def policy(s):
    p = s["remediation_plan"]
    allowed = (
        p == plan(s["incident_id"], s["remediation_version"], p["pages"])
        and digest(p) == s["remediation_hash"]
        and s["evidence_verification"]["sufficient"]
    )
    endpoint = env("OPA_URL")
    if endpoint and allowed:
        allowed = (
            httpx.post(endpoint + "/v1/data/rca/allow", json={"input": p}, timeout=4)
            .raise_for_status()
            .json()
            .get("result")
            is True
        )
    return {"allowed": allowed and (demo or bool(endpoint)), "opa": bool(endpoint)}


class Preview:
    name = "preview"

    def execute(self, pages, run):
        return measure(pages), ["Local in-memory simulation. No container."], False


class Docker:
    name = "docker"

    def execute(self, pages, run):
        name = "rca-" + run
        runtime = env("SANDBOX_RUNTIME", "runc")
        if runtime not in (["runc", "runsc", "kata"] if demo else ["runsc", "kata"]):
            raise ValueError("Runtime denied")
        args = [
            "docker",
            "run",
            "--pull=never",
            "--name",
            name,
            "--runtime",
            runtime,
            "--network=none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,nodev,size=16m",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=128m",
            "--memory-swap=128m",
            "--cpus=0.5",
            "--pids-limit=32",
            "--user=65534:65534",
            "rca-fixture:1",
            str(pages),
        ]
        try:
            done = subprocess.run(
                args, capture_output=True, text=True, timeout=40, check=False
            )
            if done.returncode not in (0, 1):
                raise RuntimeError("Fixture unavailable")
            lines = done.stdout.splitlines()
            return (
                json.loads(lines[-1]),
                lines[:-1] + done.stderr.splitlines(),
                done.returncode == 0,
            )
        finally:
            subprocess.run(
                ["docker", "rm", "-f", name],
                timeout=10,
                capture_output=True,
                check=True,
            )


def validate(s):
    if not policy(s)["allowed"]:
        raise ValueError("Denied")
    engine = {"preview": Preview, "docker": Docker}[
        env("SANDBOX", "preview" if demo else "docker")
    ]()
    if not demo and isinstance(engine, Preview):
        raise ValueError("Preview disabled")
    start = time.monotonic()
    result, logs, isolated = engine.execute(
        s["remediation_plan"]["pages"], s["sandbox_id"]
    )
    t = result["tests"]
    if set(t) != {
        "reproduction",
        "write",
        "read",
        "integrity",
        "headroom",
        "configuration",
        "isolated_db",
    }:
        raise ValueError("Incomplete test report")
    passed = sum(v is True for v in t.values())
    status = (
        "not validated"
        if not t["reproduction"]
        else "failed"
        if passed != len(t)
        else "passed"
        if isolated
        else "preview"
        if engine.name == "preview"
        else "failed"
    )
    return dict(
        **result,
        validation_id=s["sandbox_id"],
        runtime=engine.name,
        status=status,
        hash=s["remediation_hash"],
        version=s["remediation_version"],
        tests_total=len(t),
        tests_passed=passed,
        tests_failed=len(t) - passed,
        execution_logs=logs,
        duration=round(time.monotonic() - start, 3),
        limitations=["Synthetic SQLite only. Not verified in production."],
    )
