"""PostgreSQL incident store and persistent pgvector retrieval."""

import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from knowledge import get_embeddings, hashed_embedding
from workflow import Store, WorkflowError, new_incident


class PostgresStore(Store):
    backend = "postgresql"

    def __init__(self, dsn):
        self.dsn = dsn
        with self.connection() as db, db:
            db.execute("CREATE EXTENSION IF NOT EXISTS vector")
            db.execute("""CREATE TABLE IF NOT EXISTS incidents (
                id text PRIMARY KEY, body jsonb NOT NULL, ordinal bigint GENERATED ALWAYS AS IDENTITY
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_embeddings (
                model text NOT NULL, content_hash text NOT NULL, embedding vector NOT NULL,
                PRIMARY KEY (model, content_hash)
            )""")

    def connection(self):
        return closing(psycopg.connect(self.dsn, connect_timeout=5))

    def list(self):
        with self.connection() as db:
            return [row[0] for row in db.execute("SELECT body FROM incidents ORDER BY ordinal DESC")]

    def read(self, db, id, *, lock=False):
        statement = "SELECT body FROM incidents WHERE id = %s"
        if lock:
            statement += " FOR UPDATE"
        row = db.execute(statement, (id,)).fetchone()
        if row is None:
            raise WorkflowError("Incident was not found.", 404)
        return row[0]

    def create(self, alert):
        incident = new_incident(alert)
        with self.connection() as db, db:
            if self.insert(db, incident):
                return incident, True
            saved = self.read(db, incident["id"])
            if saved["alert"] != alert:
                raise WorkflowError("Alert ID already exists with different attributes.")
            return saved, False

    def insert(self, db, incident):
        return db.execute(
            "INSERT INTO incidents (id, body) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
            (incident["id"], Jsonb(incident)),
        ).rowcount == 1

    def change(self, id, perform):
        with self.connection() as db, db:
            incident = self.read(db, id, lock=True)
            perform(incident)
            db.execute("UPDATE incidents SET body = %s WHERE id = %s", (Jsonb(incident), id))
            return incident

    def vector_ranker(self, query, documents, model):
        embedding_model = "ollama:" + model if model else "token-hash-v1"
        hashes = [hashlib.sha256(document.encode()).hexdigest() for document in documents]
        unique = dict(zip(hashes, documents))
        with self.connection() as db, db:
            existing = {row[0] for row in db.execute(
                "SELECT content_hash FROM knowledge_embeddings WHERE model = %s AND content_hash = ANY(%s)",
                (embedding_model, hashes),
            )}
            missing = {key: text for key, text in unique.items() if key not in existing}
            texts = [query, *missing.values()]
            vectors = get_embeddings(texts, model) if model else [hashed_embedding(text) for text in texts]
            if missing:
                with db.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO knowledge_embeddings VALUES (%s, %s, %s::vector)
                           ON CONFLICT (model, content_hash) DO NOTHING""",
                        [(embedding_model, key, json.dumps(vector))
                         for key, vector in zip(missing, vectors[1:], strict=True)],
                    )
            return [row[0] - 1 for row in db.execute(
                """SELECT wanted.position
                   FROM unnest(%s::text[]) WITH ORDINALITY AS wanted(content_hash, position)
                   JOIN knowledge_embeddings AS stored USING (content_hash)
                   WHERE model = %s
                   ORDER BY stored.embedding <=> %s::vector, wanted.position""",
                (hashes, embedding_model, json.dumps(vectors[0])),
            )]

    def import_sqlite(self, path):
        inserted = 0
        source = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source, uri=True)) as old, self.connection() as db, db:
            for row in old.execute("SELECT body FROM incidents ORDER BY rowid"):
                incident = json.loads(row[0])
                if self.insert(db, incident):
                    inserted += 1
                elif self.read(db, incident["id"]) != incident:
                    raise WorkflowError(f"Incident {incident['id']} differs. Import was rolled back.")
        return inserted


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file() or not os.environ.get("RCA_DATABASE_URL"):
        raise SystemExit("Set RCA_DATABASE_URL and pass an existing SQLite database path.")
    print(f"Imported {PostgresStore(os.environ['RCA_DATABASE_URL']).import_sqlite(sys.argv[1])} incidents.")
