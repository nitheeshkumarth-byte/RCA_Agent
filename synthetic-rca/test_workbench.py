"""Regression tests for the live workflow and its immutable approval boundary."""

import hashlib
import io
import json
import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app import create_app
from knowledge import assess, retrieve
from postgres_store import PostgresStore
from rca_model import TIMESTAMP, load_model, predict
from telemetry import SYNDROMES, episode, features
from workflow import RUNBOOK, WORKER, now


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        dsn = os.environ.get("RCA_TEST_DATABASE_URL")
        if not dsn or not os.environ.get("RCA_SANDBOX_URL"):
            self.skipTest("Set RCA_TEST_DATABASE_URL and RCA_SANDBOX_URL to run integration tests.")
        schema = "rca_test_" + uuid4().hex
        with psycopg.connect(dsn) as db:
            db.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(self.drop_schema, dsn, schema)
        env = patch.dict(os.environ, {"RCA_WEBHOOK_TOKEN": "demo-key",
                                      "RCA_OLLAMA_MODEL": "", "RCA_OLLAMA_EMBED_MODEL": ""})
        env.start()
        self.addCleanup(env.stop)
        self.db = make_conninfo(dsn, options=f"-csearch_path={schema},public")
        self.clients = ExitStack()
        self.addCleanup(self.clients.close)
        self.restart()

    @staticmethod
    def drop_schema(dsn, schema):
        with psycopg.connect(dsn) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def restart(self):
        self.clients.close()
        self.client = self.clients.enter_context(
            TestClient(create_app(self.db), base_url="http://localhost", follow_redirects=False)
        )
        session = self.client.get("/session")
        self.assertEqual(session.status_code, 200)
        self.csrf = session.json()["csrf"]

    def demo(self, scenario="payment_outage"):
        response = self.client.post("/demo", json={"scenario": scenario}, headers={"X-CSRF-Token": self.csrf})
        self.assertEqual(response.status_code, 201)
        self.url = "/incidents/" + response.json()["id"]
        return self.state()

    def state(self):
        response = self.client.get(self.url, headers={"Accept": "application/json"})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def advance(self, status, expected=200):
        response = self.client.post(self.url + "/advance", json={"status": status},
                                    headers={"X-CSRF-Token": self.csrf})
        self.assertEqual(response.status_code, expected)
        return response.json()

    def review(self, incident, action, expected=200, **data):
        plan = incident["plan"]
        payload = {"decision": action, "version": plan["version"], "plan_hash": plan["hash"],
                   "run_id": incident["runs"][-1]["id"], **data}
        response = self.client.post(self.url + "/review", json=payload, headers={"X-CSRF-Token": self.csrf})
        self.assertEqual(response.status_code, expected)
        return response.json()

    def start_review(self, scenario="payment_outage"):
        self.demo(scenario)
        for stage in ("received", "collected", "diagnosed", "planned"):
            current = self.advance(stage)
            self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(current["model_decision"]["label"], scenario)
        self.assertTrue(all(record["source"].startswith("Synthetic ") for record in current["evidence"]))
        return current

    def test_incompatible_predicted_plan_cannot_run_on_another_sandbox_fault(self):
        self.demo("payment_lock")
        for stage in ("received", "collected", "diagnosed"):
            current = self.advance(stage)
        self.assertEqual(current["plan"]["scenario"], "payment_lock")
        store = PostgresStore(self.db)
        store.change(current["id"], lambda state: state["alert"].update(scenario="payment_lookup"))
        blocked = self.advance("planned")
        self.assertEqual(blocked["status"], "escalated")
        self.assertEqual(blocked["runs"], [])

    def test_sandbox_scenarios_can_be_revised_and_exported(self):
        for scenario, before_key, broken, corrected, ineffective in (
            ("payment_lock", "db_code", "55P03", "00000", "keep_open"),
            ("payment_lookup", "scan", "Seq Scan", "Index Scan", "creation"),
            ("payment_permissions", "db_code", "42501", "00000", "read_only"),
            ("payment_schema", "db_code", "42703", "00000", "note_column"),
        ):
            with self.subTest(scenario=scenario):
                tested = self.start_review(scenario)
                self.assertEqual(tested["runs"][-1]["before"][before_key], broken)
                self.assertEqual(tested["runs"][-1]["after"][before_key], corrected)
                self.assertTrue(tested["runs"][-1]["passed"])
                self.review(tested, "edit", expected=400, option="arbitrary-action")
                self.review(tested, "edit", option=ineffective)
                failed = self.advance("planned")
                self.assertFalse(failed["runs"][-1]["passed"])
                self.review(failed, "approve", expected=409)
                self.review(failed, "edit", option=tested["plan"]["option"])
                recovered = self.advance("planned")
                self.assertTrue(recovered["runs"][-1]["passed"])
                self.review(recovered, "approve")
                self.assertEqual(self.client.get(self.url + "/package").status_code, 200)

    def test_revised_handoff_persists_and_exports_exact_worker(self):
        original = self.start_review()
        self.assertEqual(original["runs"][0]["before"]["db_code"], "53100")
        self.assertIn("pgvector", original["retrieval_mode"])
        self.assertTrue(original["runs"][0]["passed"])
        self.assertEqual(self.client.get(self.url + "/package").status_code, 409)
        revised = self.review(original, "edit", retention_days=14, reason="Keep younger recovery points.")
        self.assertEqual(revised["status"], "planned")
        self.review(original, "approve", expected=409)
        self.restart()
        self.assertEqual(self.state()["plan"]["version"], 2)
        tested = self.advance("planned")
        self.assertEqual(tested["runs"][1]["before"]["disk_percent"], 100)
        self.assertEqual(tested["runs"][1]["after"]["http_status"], 200)
        self.assertEqual(tested["runs"][1]["files"], ["backup-19d.bin", "backup-27d.bin"])
        self.review(original, "approve", expected=409)
        approved = self.review(tested, "approve")
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.restart()
        artifact = self.client.get(self.url + "/package")
        self.assertEqual(artifact.status_code, 200)
        with ZipFile(io.BytesIO(artifact.content)) as archive:
            manifest = json.loads(archive.read("approved-plan.json"))
            self.assertEqual(manifest["plan"], approved["plan"])
            self.assertEqual(manifest["sandbox_run"]["id"], approved["approval"]["run_id"])
            self.assertEqual(hashlib.sha256(archive.read("sandbox_reproduction.py")).hexdigest(),
                             approved["plan"]["worker_hash"])
        self.assertIn("sandbox-tested and reviewer-approved",
                      [record["validation_status"] for record in self.client.get("/incidents").json()["knowledge"]])

    def test_failed_retest_cannot_be_approved(self):
        original = self.start_review()
        self.review(original, "edit", retention_days=30)
        failed = self.advance("planned")
        self.assertFalse(failed["runs"][1]["passed"])
        self.assertEqual(failed["runs"][1]["after"]["http_status"], 503)
        self.review(failed, "approve", expected=409)
        rejected = self.review(failed, "reject", reason="Failed API recovery.")
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(self.client.get(self.url + "/package").status_code, 409)

    def test_missing_evidence_escalates_with_bounded_attempts(self):
        self.demo("missing_evidence")
        incident = self.advance("received")
        self.assertEqual(incident["status"], "escalated")
        self.assertEqual(incident["collection_attempts"], 2)
        self.assertIsNone(incident["plan"])

    def test_policy_refuses_invalid_retention_and_unknown_scope(self):
        original = self.start_review()
        self.review(original, "edit", expected=400, retention_days=10)
        with patch("workflow.WORKER", WORKER.with_name("workflow.py")):
            self.review(original, "edit", retention_days=14)
        result = self.advance("planned")
        self.assertEqual(result["status"], "escalated")
        self.assertEqual(len(result["runs"]), 1)

    def test_webhook_authentication_validation_and_deduplication(self):
        schema = self.client.get("/openapi.json")
        self.assertEqual(schema.status_code, 200)
        self.assertIn("post", schema.json()["paths"]["/investigate"])
        self.assertEqual(self.client.post("/demo", content=b"x" * 16_385,
                                          headers={"Content-Type": "application/json"}).status_code, 413)
        alert = {"id": "PAY-WEBHOOK", "host": "zabbix-lab", "service": "payments",
                 "severity": "critical", "timestamp": now(), "scenario": "payment_outage"}
        self.assertEqual(self.client.post("/investigate", json=alert).status_code, 401)
        headers = {"Authorization": "Bearer demo-key"}
        self.assertEqual(self.client.post("/investigate", json={**alert, "timestamp": "today"},
                                          headers=headers).status_code, 400)
        created = self.client.post("/investigate", json=alert, headers=headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["status"], "review", created.json()["timeline"])
        duplicate = self.client.post("/investigate", json=alert, headers=headers)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()["runs"], created.json()["runs"])
        self.assertEqual(self.client.post("/investigate", json={**alert, "severity": "warning"},
                                          headers=headers).status_code, 409)
        self.assertEqual(self.client.post("/demo", json={"scenario": "payment_outage"}).status_code, 403)


class AssessmentTest(unittest.TestCase):
    def test_local_model_classifies_evidence_and_abstains_when_signals_are_missing(self):
        model = load_model()
        for label in SYNDROMES:
            with self.subTest(label=label):
                decision = predict(features(episode(label, 139, TIMESTAMP)), model)
                self.assertEqual(decision["label"], label)
                self.assertTrue(decision["signals"])
        self.assertIsNone(predict(features(episode("healthy", 139, TIMESTAMP)), model)["label"])
        self.assertIsNone(predict(features([]), model)["label"])

    @patch.dict(os.environ, {"RCA_OLLAMA_MODEL": "test-chat", "RCA_OLLAMA_EMBED_MODEL": "test-embed"})
    def test_optional_model_rejects_uncollected_evidence_and_fuses_retrieval(self):
        evidence = [{"id": "E1", "summary": "storage quota exhausted"}]
        with patch("knowledge.ollama", return_value={"message": {"content":
                '{"summary":"Storage is full.","evidence_ids":["E99"]}'}}):
            self.assertTrue(assess(evidence)["unavailable"])
        with patch("knowledge.ollama", return_value={"message": {"content":
                '{"summary":"Storage is full.","evidence_ids":["E1"]}'}}):
            self.assertEqual(assess(evidence)["evidence_ids"], ["E1"])
        with patch("knowledge.ollama", return_value={"embeddings": [[1, 2], [1, 2]]}):
            guides, mode = retrieve(evidence, RUNBOOK, [], "payments")
        self.assertEqual(mode, "hybrid lexical and dense")
        self.assertEqual(guides[0]["id"], RUNBOOK["id"])


if __name__ == "__main__":
    unittest.main()
