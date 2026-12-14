"""Import a local document via the curator endpoint."""

import json
import os
from argparse import ArgumentParser
from pathlib import Path

import httpx

parser = ArgumentParser()
parser.add_argument("file", type=Path)
parser.add_argument("--approved", action="store_true")
parser.add_argument("--kind", default="runbook")
parser.add_argument("--version", default=1, type=int)
args = parser.parse_args()
p = args.file
if p.stat().st_size > 10_000_000:
    raise ValueError("File too large")
match p.suffix.lower():
    case ".docx":
        from docx import Document

        text = "\n".join(x.text for x in Document(p).paragraphs)
    case ".pdf":
        from pypdf import PdfReader

        text = "\n".join(x.extract_text() for x in PdfReader(p).pages)
    case ".json":
        text = json.dumps(json.loads(p.read_text(encoding="utf-8")), indent=2)
    case ".md" | ".txt":
        text = p.read_text(encoding="utf-8")
    case _:
        raise ValueError("Unsupported file type")
token = os.getenv("RCA_TOKEN")
print(
    httpx.post(
        os.getenv("RCA_URL", "http://127.0.0.1:8000") + "/api/knowledge",
        headers={"Authorization": "Bearer " + token} if token else {},
        json={
            "title": p.stem,
            "text": text,
            "source": p.name,
            "kind": args.kind,
            "approved": args.approved,
            "version": args.version,
        },
        timeout=60,
    )
    .raise_for_status()
    .json()
)
