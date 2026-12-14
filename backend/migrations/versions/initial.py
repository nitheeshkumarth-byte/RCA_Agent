from alembic import op

from backend.app.database import meta

revision = "001"
down_revision = None


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    meta.create_all(op.get_bind())
