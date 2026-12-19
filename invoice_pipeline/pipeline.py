"""Ties the steps together: ingest, validate, check duplicates, post with retry, audit."""

import time
from pathlib import Path

from . import ingest
from .audit import AuditLog
from .duplicates import find_duplicate, idempotency_key
from .ledger import Ledger, TransientError, build_entry
from .validate import validate

MAX_ATTEMPTS = 3


def post_with_retry(ledger: Ledger, entry: dict, audit: AuditLog, ref: str, backoff: float = 0.0) -> bool:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            wrote = ledger.post(entry)
            audit.append("posted" if wrote else "post_skipped_already_present", ref,
                         attempt=attempt, key=entry["idempotency_key"])
            return wrote
        except TransientError as exc:
            audit.append("post_failed_transient", ref, attempt=attempt, error=str(exc))
            if attempt == MAX_ATTEMPTS:
                raise
            time.sleep(backoff * attempt)
    return False  # unreachable; keeps type checkers quiet


def process(path, ledger: Ledger, audit: AuditLog, backoff: float = 0.0) -> str:
    """Process one file. Returns the outcome: rejected, duplicate, needs_review or posted."""
    ref = Path(path).name
    audit.append("received", ref)
    try:
        inv = ingest.load(path)
    except Exception as exc:  # malformed JSON/XML or unknown file type
        audit.append("rejected", ref, errors=[f"could not parse: {exc}"])
        return "rejected"

    errors = validate(inv)
    if errors:
        audit.append("rejected", ref, errors=errors)
        return "rejected"
    audit.append("validated", ref)

    kind, match = find_duplicate(inv, ledger.entries())
    if kind == "exact":
        audit.append("duplicate", ref, matches=match["invoice_number"])
        return "duplicate"
    if kind == "review":
        audit.append("needs_review", ref, possible_duplicate_of=match["invoice_number"])
        return "needs_review"

    entry = build_entry(inv, idempotency_key(inv["supplier_id"], inv["invoice_number"]))
    post_with_retry(ledger, entry, audit, ref, backoff)
    return "posted"
