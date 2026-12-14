import hashlib
import json
from datetime import UTC, datetime
from os import getenv as env
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


def uid():
    return str(uuid4())


def now():
    return datetime.now(UTC).isoformat()


def digest(x):
    return hashlib.sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


db = env("DATABASE_URL") or "postgresql+psycopg://localhost/rca"
demo = env("MODE", "enterprise") == "demo"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Alert(Strict):
    event_id: str = Field(min_length=1, max_length=100, pattern=r"^[\w.:-]+$")
    host: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")
    service: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,80}$")
    summary: str = Field(min_length=1, max_length=240)
    severity: Literal["critical", "high", "medium", "low"]
    timestamp: AwareDatetime
    fixture: (
        Literal[
            "storage",
            "conflict",
            "missing",
            "cpu",
            "memory",
            "pool",
            "application",
            "slow",
            "network",
            "dependency",
            "injection",
            "outage",
        ]
        | None
    ) = None


class Decision(Strict):
    action: Literal["approve", "reject", "investigate", "edit", "retest"]
    version: int = Field(gt=0)
    hash: str = Field(pattern="^[a-f0-9]{64}$")
    comment: str = Field(max_length=500)
    pages: int | None = Field(default=None, ge=4, le=256)


class Document(Strict):
    title: str = Field(min_length=1, max_length=140)
    text: str = Field(min_length=1, max_length=60000)
    source: str = Field(max_length=180)
    kind: Literal["runbook", "incident", "sop", "ticket", "documentation", "validation"]
    approved: bool = False
    version: int = Field(default=1, ge=1)
    incident_type: str = Field(default="general", max_length=120)
    readers: list[str] = Field(default_factory=list, max_length=100)
    evidence_references: list[str] = Field(default_factory=list, max_length=100)
