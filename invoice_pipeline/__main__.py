"""Run the demo: python -m invoice_pipeline [files...]  (defaults to fixtures/, writes to out/)."""

import sys
from pathlib import Path

from .audit import AuditLog
from .ledger import FlakyLedger
from .pipeline import process

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or sorted((ROOT / "fixtures").glob("*.*"))
    files.append(files[0])  # re-upload the first file to show the duplicate guard

    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    for name in ("ledger.jsonl", "audit.jsonl"):  # reset only the demo's own files, never the whole folder
        (out / name).unlink(missing_ok=True)
    ledger = FlakyLedger(out / "ledger.jsonl", failures=1)  # first post times out after writing
    audit = AuditLog(out / "audit.jsonl")

    for f in files:
        print(f"{f.name:<32} {process(f, ledger, audit)}")

    print(f"\nledger entries: {len(ledger.entries())}  ({out / 'ledger.jsonl'})")
    print(f"audit records:  {len(audit.records())}  chain intact: {audit.verify()}  ({out / 'audit.jsonl'})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
