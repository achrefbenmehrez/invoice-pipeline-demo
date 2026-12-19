# invoice-pipeline-demo

A small invoice ingestion pipeline in plain Python. It reads supplier invoices, checks them, catches duplicates, posts them to a ledger file exactly once, and records every step in an audit log.

This is a demo with synthetic data. It is inspired by problems I solved in production, but it contains no client code and no real company data. All supplier names are fictional.

## What it shows

- **Ingestion** from two formats: JSON and a simplified UBL-like XML.
- **Validation** of required fields, currency, line amounts (quantity x unit price), tax total and invoice total. Money is `Decimal`, rounded half up to the cent.
- **Duplicate detection** in two tiers: exact (same supplier and invoice number) is refused, fuzzy (same supplier, same amount, dates within 7 days) is held for a person to review.
- **Idempotent posting**: each ledger entry carries an idempotency key, so a retry or a re-upload cannot create a second entry.
- **A transient failure and retry**: the demo ledger times out after accepting the first write, which is the case where naive retries double-post.
- **An append-only audit log**, hash-chained so an edited or deleted record is detectable.

## How to run

Python 3.11 or newer. No runtime dependencies; pytest for the tests.

```bash
python -m venv .venv && . .venv/bin/activate && pip install pytest && pytest
```

On Windows, activate with `.venv\Scripts\activate` instead.

To run the pipeline over the fixtures:

```bash
python -m invoice_pipeline
```

Expected output:

```
01-bluefin-paper.json            posted
02-harbor-lane.xml               posted
03-bluefin-paper-resend.json     needs_review
04-copperleaf-bad-total.json     rejected
01-bluefin-paper.json            duplicate

ledger entries: 2
audit records:  15  chain intact: True
```

The ledger and the audit log are written to `out/` as JSON lines, so you can open them and read each step. The first file is posted even though the ledger times out on it: the retry finds the entry already present and stops.

## Where to look

| File | What it does |
|---|---|
| `invoice_pipeline/ingest.py` | Parses JSON and XML into one dict shape |
| `invoice_pipeline/validate.py` | Business rules, returns a list of readable errors |
| `invoice_pipeline/duplicates.py` | Idempotency key and the exact and fuzzy checks |
| `invoice_pipeline/ledger.py` | Balanced ledger entries, idempotent `post`, the flaky ledger |
| `invoice_pipeline/audit.py` | Append-only, hash-chained audit log |
| `invoice_pipeline/pipeline.py` | The flow from file to outcome, with retry |
| `tests/test_pipeline.py` | 25 tests; start with `test_retry_after_timeout_does_not_create_a_second_entry` |

## Design notes

**Why idempotency keys.** A call to an accounting system can fail after the write has landed: the request times out, but the entry exists. The caller cannot tell this apart from a failed write. If it retries without a key, the invoice is paid twice. With a key derived from the invoice itself (supplier ID plus invoice number, normalised for case and spaces), every attempt carries the same key and the ledger refuses the second write. The same key also stops a user from uploading the same file twice. The key comes from the data, not from a random request ID, so it survives restarts and re-uploads.

**How duplicates are found.** The exact check compares idempotency keys. The fuzzy check catches the common case where a supplier resends an invoice with a retyped number: same supplier, same total and currency, issue dates within a window (7 days here). Those are not posted. They are marked `needs_review` because a false positive should cost a person a minute, while a false negative costs real money.

**Ledger entries.** Each invoice becomes a balanced entry: debit purchases (net), debit VAT receivable (tax), credit accounts payable (total). The account codes are placeholders.

**Audit log.** Each record stores the hash of the record before it. The class has no update or delete method, and the file is only opened for append. `verify()` walks the chain, so editing or removing a line is detected. In production this would live in a store that enforces append-only access, such as a table with insert-only permissions or object storage with retention locks.

**Known limits, on purpose.** The file ledger checks the key and then appends, which is safe for one process only. A real system would put a unique constraint on the key in the database. The XML parser is the standard library one; untrusted uploads should go through `defusedxml`.

## Deliberately left out

- **OCR** and PDF parsing. Input is already structured.
- **Authentication** and an HTTP API. The pipeline is a library and a CLI.
- **Multi-tenancy.** In a multi-tenant system the tenant ID would be part of the idempotency key.
- Currency conversion, partial payments, credit notes, and a real database.
