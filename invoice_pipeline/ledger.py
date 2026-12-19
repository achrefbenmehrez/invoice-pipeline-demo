"""Accounting export: balanced ledger entries in a JSON-lines file, keyed by idempotency key."""

import json
from pathlib import Path

from .validate import line_tax


class TransientError(Exception):
    """A failure worth retrying, such as a timeout from the accounting system."""


def build_entry(inv: dict, key: str) -> dict:
    net = sum(line["amount"] for line in inv["lines"])
    tax = sum(line_tax(line) for line in inv["lines"])
    return {
        "idempotency_key": key,
        "supplier_id": inv["supplier_id"],
        "invoice_number": inv["invoice_number"],
        "issue_date": inv["issue_date"].isoformat(),
        "currency": inv["currency"],
        "total": str(inv["total"]),
        "postings": [
            {"account": "6000 Purchases", "debit": str(net), "credit": "0.00"},
            {"account": "4456 VAT receivable", "debit": str(tax), "credit": "0.00"},
            {"account": "4010 Accounts payable", "debit": "0.00", "credit": str(inv["total"])},
        ],
    }


class Ledger:
    def __init__(self, path):
        self.path = Path(path)

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]

    def post(self, entry: dict) -> bool:
        """Write the entry unless its key is already present. Returns True if it wrote.

        shortcut: the check-then-append is safe for one process only. A real system
        would put a unique constraint on the key in the database and treat the
        conflict as "already posted".
        """
        if any(e["idempotency_key"] == entry["idempotency_key"] for e in self.entries()):
            return False
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
        return True


class FlakyLedger(Ledger):
    """Simulates the worst kind of transient failure: the write lands, then the call times out.

    Without an idempotency key the caller cannot tell this apart from a failed write,
    so a naive retry would post the invoice twice.
    """

    def __init__(self, path, failures: int = 1):
        super().__init__(path)
        self.failures_left = failures

    def post(self, entry: dict) -> bool:
        wrote = super().post(entry)
        if self.failures_left > 0:
            self.failures_left -= 1
            raise TransientError("accounting system timed out after accepting the write")
        return wrote
