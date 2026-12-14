"""Allow PostgreSQL to estimate model selectivity before ANN retrieval."""

from alembic import op

revision = "003"
down_revision = "002"


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE STATISTICS embedding_model_stats ON
          (coalesce(payload->>'model','bge-m3')) FROM knowledge_embeddings""")
        op.execute("ANALYZE knowledge_embeddings")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP STATISTICS embedding_model_stats")
