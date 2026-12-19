import copy
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from invoice_pipeline import ingest
from invoice_pipeline.audit import AuditLog
from invoice_pipeline.duplicates import find_duplicate, idempotency_key
from invoice_pipeline.ledger import FlakyLedger, Ledger, TransientError, build_entry
from invoice_pipeline.pipeline import post_with_retry, process
from invoice_pipeline.validate import validate

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GOOD_JSON = FIXTURES / "01-bluefin-paper.json"
GOOD_XML = FIXTURES / "02-harbor-lane.xml"
RESEND = FIXTURES / "03-bluefin-paper-resend.json"
BAD_TOTAL = FIXTURES / "04-copperleaf-bad-total.json"


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "ledger.jsonl")


@pytest.fixture
def audit(tmp_path):
    return AuditLog(tmp_path / "audit.jsonl")


def good_invoice():
    return ingest.load(GOOD_JSON)


# --- ingestion and validation -------------------------------------------------

def test_json_and_xml_fixtures_are_valid():
    assert validate(ingest.load(GOOD_JSON)) == []
    xml = ingest.load(GOOD_XML)
    assert validate(xml) == []
    assert xml["supplier_id"] == "SUP-200" and xml["total"] == Decimal("1123.85")


def test_wrong_invoice_total_is_rejected():
    errors = validate(ingest.load(BAD_TOTAL))
    assert errors == ["invoice total 350.00 != net 300.00 + tax 60.00"]


def test_wrong_line_amount_is_rejected():
    inv = good_invoice()
    inv["lines"][0]["amount"] = Decimal("120.00")
    assert any("line 1: amount 120.00" in e for e in validate(inv))


def test_wrong_tax_total_is_rejected():
    inv = good_invoice()
    inv["tax_total"] = Decimal("45.00")
    assert any(e.startswith("tax total 45.00") for e in validate(inv))


@pytest.mark.parametrize("field", ["supplier_id", "invoice_number", "issue_date", "currency", "total"])
def test_missing_required_field_is_rejected(field):
    inv = good_invoice()
    inv[field] = None
    assert f"missing or invalid field: {field}" in validate(inv)


def test_unsupported_currency_is_rejected():
    inv = good_invoice()
    inv["currency"] = "XYZ"
    assert "unsupported currency: XYZ" in validate(inv)


def test_non_numeric_amount_is_reported_not_crashing():
    data = json.loads(GOOD_JSON.read_text())
    data["lines"][0]["unit_price"] = "twelve"
    inv = ingest.from_json(json.dumps(data))
    assert any("missing or invalid unit_price" in e for e in validate(inv))


def test_unparseable_file_is_rejected_and_audited(tmp_path, ledger, audit):
    broken = tmp_path / "broken.xml"
    broken.write_text("<Invoice><ID>oops</Invoice>")
    assert process(broken, ledger, audit) == "rejected"
    assert audit.records()[-1]["action"] == "rejected"
    assert ledger.entries() == []


# --- duplicate detection --------------------------------------------------------

def test_reupload_is_an_exact_duplicate(ledger, audit):
    assert process(GOOD_JSON, ledger, audit) == "posted"
    assert process(GOOD_JSON, ledger, audit) == "duplicate"
    assert len(ledger.entries()) == 1


def test_key_ignores_case_and_whitespace():
    assert idempotency_key("sup-100", " bps-2026-0412 ") == idempotency_key("SUP-100", "BPS-2026-0412")


def test_same_supplier_amount_and_close_date_is_flagged_for_review(ledger, audit):
    process(GOOD_JSON, ledger, audit)
    assert process(RESEND, ledger, audit) == "needs_review"
    assert len(ledger.entries()) == 1
    assert audit.records()[-1]["detail"] == {"possible_duplicate_of": "BPS-2026-0412"}


def test_fuzzy_match_respects_the_date_window(ledger):
    ledger.post(build_entry(good_invoice(), "k1"))
    later = good_invoice()
    later["invoice_number"] = "BPS-2026-0999"
    later["issue_date"] = date(2026, 11, 30)  # 27 days after the original
    assert find_duplicate(later, ledger.entries()) == (None, None)


def test_different_amount_is_not_a_fuzzy_match(ledger):
    ledger.post(build_entry(good_invoice(), "k1"))
    other = copy.deepcopy(good_invoice())
    other["invoice_number"] = "BPS-2026-0413"
    other["total"] = Decimal("269.77")
    assert find_duplicate(other, ledger.entries()) == (None, None)


# --- idempotent posting (the key behaviour) ------------------------------------

def test_retry_after_timeout_does_not_create_a_second_entry(tmp_path, audit):
    """The write succeeds but the call times out. The retry must not post again."""
    ledger = FlakyLedger(tmp_path / "ledger.jsonl", failures=1)
    assert process(GOOD_JSON, ledger, audit) == "posted"

    entries = ledger.entries()
    assert len(entries) == 1
    assert entries[0]["idempotency_key"] == idempotency_key("SUP-100", "BPS-2026-0412")
    actions = [r["action"] for r in audit.records()]
    assert actions[-2:] == ["post_failed_transient", "post_skipped_already_present"]


def test_posting_the_same_entry_twice_writes_once(ledger):
    entry = build_entry(good_invoice(), "same-key")
    assert ledger.post(entry) is True
    assert ledger.post(entry) is False
    assert len(ledger.entries()) == 1


def test_retry_gives_up_after_max_attempts(tmp_path, audit):
    ledger = FlakyLedger(tmp_path / "ledger.jsonl", failures=10)
    with pytest.raises(TransientError):
        post_with_retry(ledger, build_entry(good_invoice(), "k"), audit, "x")
    assert len(ledger.entries()) == 1  # still one entry, however many attempts


def test_ledger_entry_is_balanced():
    entry = build_entry(good_invoice(), "k")
    debit = sum(Decimal(p["debit"]) for p in entry["postings"])
    credit = sum(Decimal(p["credit"]) for p in entry["postings"])
    assert debit == credit == Decimal("269.76")


# --- audit log --------------------------------------------------------------------

def test_audit_log_only_grows(tmp_path, ledger, audit):
    process(GOOD_JSON, ledger, audit)
    before = audit.path.read_bytes()
    process(GOOD_XML, ledger, audit)
    after = audit.path.read_bytes()
    assert after.startswith(before) and len(after) > len(before)
    assert [r["seq"] for r in audit.records()] == list(range(1, len(audit.records()) + 1))
    assert audit.verify()


def test_editing_an_audit_record_is_detected(ledger, audit):
    process(GOOD_JSON, ledger, audit)
    lines = audit.path.read_text().splitlines()
    record = json.loads(lines[0])
    record["action"] = "something_else"
    lines[0] = json.dumps(record, sort_keys=True)
    audit.path.write_text("\n".join(lines) + "\n")
    assert not audit.verify()


def test_deleting_an_audit_record_is_detected(ledger, audit):
    process(GOOD_JSON, ledger, audit)
    lines = audit.path.read_text().splitlines()
    audit.path.write_text("\n".join(lines[1:]) + "\n")
    assert not audit.verify()


def test_audit_log_has_no_update_or_delete_api():
    assert not any(hasattr(AuditLog, name) for name in ("update", "delete", "remove", "clear"))
