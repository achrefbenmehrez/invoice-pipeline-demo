"""Duplicate detection against invoices already posted to the ledger."""

import hashlib
from datetime import date
from decimal import Decimal

FUZZY_WINDOW_DAYS = 7


def idempotency_key(supplier_id: str, invoice_number: str) -> str:
    """Stable key for one supplier invoice. Normalised so 'INV-001 ' and 'inv-001' collide."""
    normalised = f"{str(supplier_id).strip().upper()}|{str(invoice_number).strip().upper()}"
    return hashlib.sha256(normalised.encode()).hexdigest()[:32]


def find_duplicate(inv: dict, posted: list[dict], window_days: int = FUZZY_WINDOW_DAYS):
    """Return ("exact", entry), ("review", entry) or (None, None).

    exact:  same supplier and invoice number, i.e. the same idempotency key.
    review: same supplier and total, issue dates within window_days, different number.
            Often a resend with a retyped number; a human decides.
    """
    key = idempotency_key(inv["supplier_id"], inv["invoice_number"])
    for entry in posted:
        if entry["idempotency_key"] == key:
            return "exact", entry
    for entry in posted:
        same_supplier = entry["supplier_id"].strip().upper() == str(inv["supplier_id"]).strip().upper()
        same_amount = Decimal(entry["total"]) == inv["total"] and entry["currency"] == inv["currency"]
        gap = abs((date.fromisoformat(entry["issue_date"]) - inv["issue_date"]).days)
        if same_supplier and same_amount and gap <= window_days:
            return "review", entry
    return None, None
