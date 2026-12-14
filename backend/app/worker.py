import logging
import time
from contextlib import contextmanager

from celery import Celery
from langgraph.types import Command
from sqlalchemy import text, update

from .config import db, env, now
from .database import cases, engine, log, select
from .graph import build

queue = Celery("investigation", broker=env("BROKER_URL", "memory://"))
queue.conf.update(
    task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1
)


@contextmanager
def checkpoint():
    if db.startswith("sqlite"):
        from langgraph.checkpoint.sqlite import SqliteSaver

        with SqliteSaver.from_conn_string(env("CHECKPOINT_PATH", "graph.db")) as saver:
            yield saver
    else:
        from langgraph.checkpoint.postgres import PostgresSaver

        with PostgresSaver.from_conn_string(
            db.replace("postgresql+psycopg:", "postgresql:")
        ) as saver:
            yield saver


def initialize_checkpoints():
    if db.startswith("sqlite"):
        return
    # Concurrent index creation must finish before any worker transaction.
    # Serialize simultaneous API starts with a session lock in autocommit.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("select pg_advisory_lock(77438021)"))
        try:
            with checkpoint() as saver:
                saver.setup()
        finally:
            conn.execute(text("select pg_advisory_unlock(77438021)"))


@queue.task
def process(i, revision):
    if db.startswith("sqlite"):
        return run(i, revision, False)
    # Hold a separate transaction-scoped advisory lock for the lifetime of a
    # delivery. PostgreSQL releases it on worker loss, including SIGKILL.
    with engine.begin() as guard:
        if guard.scalar(
            text("select pg_try_advisory_xact_lock(hashtextextended(:id,0))"), {"id": i}
        ):
            run(i, revision, True)


def run(i, revision, redelivery):
    where = (cases.c.id == i) & (cases.c.revision == revision)
    with engine.begin() as c:
        if not c.execute(
            update(cases)
            .where(
                where,
                cases.c.status.in_(["queued", "running"] if redelivery else ["queued"]),
            )
            .values(status="running")
        ).rowcount:
            return
        row = c.execute(select(cases).where(where)).one()
    s = row.data
    start = time.monotonic()
    try:
        with checkpoint() as saver:
            graph = build(saver)
            config = {"configurable": {"thread_id": i}, "recursion_limit": 60}
            snap = graph.get_state(config)
            data = (
                Command(resume=row.pending)
                if row.pending
                and snap.interrupts
                and row.pending["hash"] == snap.values.get("remediation_hash")
                else None
                if snap.values
                else s
            )
            if not snap.values or (
                snap.next and (not snap.interrupts or data is not None)
            ):
                for change in graph.stream(
                    data, config, stream_mode="updates", durability="sync"
                ):
                    for name, values in change.items():
                        if name == "__interrupt__":
                            continue
                        s = graph.get_state(config).values
                        with engine.begin() as c:
                            if not c.execute(
                                update(cases)
                                .where(where, cases.c.status == "running")
                                .values(data=dict(s, current_stage=name))
                            ).rowcount:
                                return
                            log(
                                c,
                                "investigation_steps",
                                s,
                                {"stage": name, "time": now()},
                            )
                            table = {
                                "policy": "policy_evaluations",
                                "generate": "remediation_versions",
                                "reason": "hypotheses",
                                "correlate": "incident_timelines",
                                "human_review": "review_decisions",
                            }.get(name)
                            if table:
                                log(c, table, s, values)
                            if name == "reason":
                                for dataset, field in [
                                    ("fishbone_analyses", "fishbone_analysis"),
                                    ("five_whys_analyses", "five_whys_analysis"),
                                ]:
                                    log(c, dataset, s, values[field])
                            if name in (
                                "investigate",
                                "reason",
                                "generate",
                                "retrieve",
                            ):
                                log(
                                    c,
                                    "agent_execution_logs",
                                    s,
                                    {
                                        "stage": name,
                                        "provider": env("MODEL_PROVIDER", "rules"),
                                        "model": env("MODEL"),
                                        "retrieval": s.get("retrieval_trace")
                                        if name == "retrieve"
                                        else None,
                                        "at": now(),
                                    },
                                )
            snap = graph.get_state(config)
            s = snap.values
            status = "review" if snap.interrupts else s["approval_status"]
    except Exception as exc:
        logging.getLogger(__name__).exception("Investigation failed %s", i)
        status = "failed"
        s = dict(s, error=type(exc).__name__)
    metrics = {
        "seconds": round(time.monotonic() - start, 3),
        "evidence": len(s.get("evidence", [])),
        "attempts": s.get("investigation_attempts", 0),
        "status": status,
    }
    with engine.begin() as c:
        if c.execute(
            update(cases)
            .where(where, cases.c.status == "running")
            .values(
                status=status,
                data=dict(s, current_stage=status, execution_metrics=metrics),
            )
        ).rowcount:
            log(c, "investigation_metrics", s, metrics)
            log(c, "audit_logs", s, {"status": status, "at": now()})
            if status == "review":
                log(c, "review_requests", s, {"hash": s["remediation_hash"]})
