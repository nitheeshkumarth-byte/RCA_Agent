import sys
import uuid
from datetime import UTC, datetime

import httpx

print(
    httpx.post(
        "http://127.0.0.1:8000/api/incidents",
        json={
            "host": "db-01",
            "service": "ledger",
            "fixture": sys.argv[1] if len(sys.argv) > 1 else "storage",
            "summary": "Database write failure",
            "event_id": str(uuid.uuid4()),
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": "critical",
        },
    )
    .raise_for_status()
    .json()
)
