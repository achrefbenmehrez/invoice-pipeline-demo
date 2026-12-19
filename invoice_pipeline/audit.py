"""Append-only audit log: one JSON line per action, hash-chained so edits are detectable."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

GENESIS = "0" * 64


def _hash(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


class AuditLog:
    def __init__(self, path):
        self.path = Path(path)

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]

    def append(self, action: str, invoice: str | None, **detail) -> dict:
        existing = self.records()
        record = {
            "seq": len(existing) + 1,
            "at": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "invoice": invoice,
            "detail": detail,
            "prev_hash": existing[-1]["hash"] if existing else GENESIS,
        }
        record["hash"] = _hash(record)
        # Mode "a" only ever adds bytes at the end; there is no update or delete method on purpose.
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")
        return record

    def verify(self) -> bool:
        """True when every record is intact and links to the one before it."""
        prev = GENESIS
        for seq, record in enumerate(self.records(), start=1):
            if record["seq"] != seq or record["prev_hash"] != prev or record["hash"] != _hash(record):
                return False
            prev = record["hash"]
        return True
