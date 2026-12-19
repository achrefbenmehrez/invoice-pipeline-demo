"""Business-rule checks. Returns a list of human-readable errors; empty means valid."""

from decimal import ROUND_HALF_UP, Decimal

ALLOWED_CURRENCIES = {"EUR", "USD", "GBP", "TND"}
REQUIRED_FIELDS = ("supplier_id", "invoice_number", "issue_date", "currency", "tax_total", "total")
CENT = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def line_tax(line: dict) -> Decimal:
    return money(line["amount"] * line["tax_rate"] / 100)


def validate(inv: dict) -> list[str]:
    errors = [f"missing or invalid field: {f}" for f in REQUIRED_FIELDS if inv.get(f) in (None, "")]

    currency = inv.get("currency")
    if currency and currency not in ALLOWED_CURRENCIES:
        errors.append(f"unsupported currency: {currency}")

    lines = inv.get("lines") or []
    if not lines:
        errors.append("invoice has no lines")

    line_errors = False
    for i, line in enumerate(lines, start=1):
        missing = [k for k in ("quantity", "unit_price", "tax_rate", "amount") if line.get(k) is None]
        if missing:
            errors.append(f"line {i}: missing or invalid {', '.join(missing)}")
            line_errors = True
            continue
        if line["quantity"] <= 0:
            errors.append(f"line {i}: quantity must be positive")
        if line["tax_rate"] < 0:
            errors.append(f"line {i}: tax rate cannot be negative")
        expected = money(line["quantity"] * line["unit_price"])
        if line["amount"] != expected:
            errors.append(f"line {i}: amount {line['amount']} != quantity x unit price {expected}")
            line_errors = True

    # Header totals are only meaningful once every line is readable and consistent.
    if lines and not line_errors and inv.get("tax_total") is not None and inv.get("total") is not None:
        net = sum((line["amount"] for line in lines), Decimal("0"))
        tax = sum((line_tax(line) for line in lines), Decimal("0"))
        if inv["tax_total"] != tax:
            errors.append(f"tax total {inv['tax_total']} != sum of line taxes {tax}")
        if inv["total"] != net + tax:
            errors.append(f"invoice total {inv['total']} != net {net} + tax {tax}")

    return errors
