"""Load invoices from JSON or a simplified UBL-like XML into one plain dict shape."""

import json
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


def _dec(value):
    """Parse a money or quantity value. Returns None when missing or not a number."""
    if value is None:
        return None
    try:
        result = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def _date(value):
    try:
        return date.fromisoformat(str(value).strip())
    except (TypeError, ValueError):
        return None


def _text(node, path):
    found = node.find(path)
    return found.text.strip() if found is not None and found.text else None


def from_json(raw: str) -> dict:
    data = json.loads(raw)
    return {
        "supplier_id": data.get("supplier", {}).get("id"),
        "supplier_name": data.get("supplier", {}).get("name"),
        "invoice_number": data.get("invoice_number"),
        "issue_date": _date(data.get("issue_date")),
        "currency": data.get("currency"),
        "lines": [
            {
                "description": line.get("description"),
                "quantity": _dec(line.get("quantity")),
                "unit_price": _dec(line.get("unit_price")),
                "tax_rate": _dec(line.get("tax_rate")),
                "amount": _dec(line.get("amount")),
            }
            for line in data.get("lines", [])
        ],
        "tax_total": _dec(data.get("tax_total")),
        "total": _dec(data.get("total")),
    }


def from_xml(raw: str) -> dict:
    # shortcut: stdlib ElementTree does not resolve external entities, but use defusedxml for untrusted uploads in production.
    root = ET.fromstring(raw)
    return {
        "supplier_id": _text(root, "AccountingSupplierParty/Party/PartyIdentification/ID"),
        "supplier_name": _text(root, "AccountingSupplierParty/Party/PartyName/Name"),
        "invoice_number": _text(root, "ID"),
        "issue_date": _date(_text(root, "IssueDate")),
        "currency": _text(root, "DocumentCurrencyCode"),
        "lines": [
            {
                "description": _text(line, "Item/Name"),
                "quantity": _dec(_text(line, "InvoicedQuantity")),
                "unit_price": _dec(_text(line, "Price/PriceAmount")),
                "tax_rate": _dec(_text(line, "Item/ClassifiedTaxCategory/Percent")),
                "amount": _dec(_text(line, "LineExtensionAmount")),
            }
            for line in root.findall("InvoiceLine")
        ],
        "tax_total": _dec(_text(root, "TaxTotal/TaxAmount")),
        "total": _dec(_text(root, "LegalMonetaryTotal/PayableAmount")),
    }


def load(path) -> dict:
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return from_json(raw)
    if path.suffix.lower() == ".xml":
        return from_xml(raw)
    raise ValueError(f"unsupported file type: {path.suffix}")
