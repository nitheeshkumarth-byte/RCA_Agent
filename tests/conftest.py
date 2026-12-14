import os
import tempfile
from pathlib import Path

root = Path(tempfile.mkdtemp())
os.environ.update(
    MODE="demo",
    DATABASE_URL="sqlite:///" + root.as_posix() + "/app.db",
    CHECKPOINT_PATH=str(root / "state.db"),
    ARTIFACT_DIR=str(root),
    BROKER_URL="",
    SANDBOX=os.getenv("TEST_RUNTIME", "preview"),
    MODEL_PROVIDER="rules",
    OPA_URL="",
    S3_BUCKET="",
    BGE_URL="",
    EMBEDDING_PROVIDER="off",
    RERANK_URL="",
    RERANK_DIR="",
    OPENSEARCH_URL="",
)
