"""Index existing payloads without rewriting tables or changing 001 records."""

from alembic import op

revision = "002"
down_revision = "001"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""CREATE INDEX ix_chunks_fts ON knowledge_chunks USING gin
 (to_tsvector('english'::regconfig,coalesce(payload->>'title','') || ' ' || coalesce(payload->>'text','')))""")
    op.execute(
        "CREATE INDEX ix_embedding_hnsw ON knowledge_embeddings USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=100)"
    )
    op.execute(
        "CREATE INDEX ix_chunks_ref ON knowledge_chunks (tenant,(payload->>'ref'))"
    )
    op.execute(
        "CREATE INDEX ix_chunk_sources ON knowledge_chunks (tenant,(payload->>'source'))"
    )
    op.execute(
        "CREATE INDEX ix_embeddings_ref ON knowledge_embeddings (tenant,(payload->>'ref'),(payload->>'model'))"
    )


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        for index in [
            "ix_embeddings_ref",
            "ix_chunk_sources",
            "ix_chunks_ref",
            "ix_embedding_hnsw",
            "ix_chunks_fts",
        ]:
            op.drop_index(index)
