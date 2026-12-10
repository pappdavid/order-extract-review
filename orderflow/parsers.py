"""Parse step: turn files into Documents. Structured formats (CSV, XML) are mapped here directly;
free text (email, extracted PDF text) is left for the extraction model."""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .models import ExtractedLine, ExtractedOrder

SUFFIXES = {".txt", ".eml", ".csv", ".xml"}

# Column layout of the (fictional) ERP export in samples/erp_export.csv.
CSV_HEADER = {"order_id": "order_ref", "customer_id": "customer_no", "order_date": "order_date",
              "delivery_date": "delivery_date", "currency": "currency", "stated_total": "order_total"}
CSV_LINE = {"sku": "sku", "description": "description", "quantity": "qty", "unit_price": "unit_price"}


@dataclass
class Document:
    source: str
    kind: str  # email | pdf_text | csv | xml
    text: str
    structured: ExtractedOrder | None = None
    error: str | None = None


def load_documents(path: Path) -> list[Document]:
    path = Path(path)
    files = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in SUFFIXES) if path.is_dir() else [path]
    docs: list[Document] = []
    for f in files:
        docs.extend(parse_file(f))
    return docs


def parse_file(path: Path) -> list[Document]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    suffix, source = path.suffix.lower(), str(path)
    if suffix == ".csv":
        return parse_csv(text, source)
    if suffix == ".xml":
        return [parse_xml(text, source)]
    kind = "email" if re.search(r"^(From|Subject):", text, re.M) else "pdf_text"
    return [Document(source, kind, text)]


def _clean(value: str | None) -> str | None:
    return value.strip() or None if value else None


def parse_csv(text: str, source: str) -> list[Document]:
    """One Document per order_ref; the document text is that order's rows, used for snippets."""
    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=";,\t")
    except (csv.Error, IndexError):
        return [Document(source, "csv", text, error="could not detect CSV layout")]
    groups: dict[str, list[dict]] = {}
    for row in csv.DictReader(io.StringIO(text), dialect=dialect):
        groups.setdefault((row.get(CSV_HEADER["order_id"]) or "").strip(), []).append(row)
    docs = []
    for ref, rows in groups.items():
        first = rows[0]
        order = ExtractedOrder(
            **{field: _clean(first.get(col)) for field, col in CSV_HEADER.items()},
            lines=[ExtractedLine(**{f: _clean(r.get(c)) for f, c in CSV_LINE.items()}) for r in rows],
        )
        snippet_text = "\n".join(dialect.delimiter.join(v or "" for v in r.values()) for r in rows)
        docs.append(Document(f"{source}#{ref or '?'}", "csv", snippet_text, structured=order))
    return docs


def parse_xml(text: str, source: str) -> Document:
    if "<!DOCTYPE" in text.upper():
        return Document(source, "xml", text, error="DOCTYPE/entities are not accepted")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return Document(source, "xml", text, error=f"malformed XML: {exc}")

    def t(el: ET.Element | None, tag: str) -> str | None:
        return _clean(el.findtext(tag)) if el is not None else None

    h = root.find("Header")
    order = ExtractedOrder(
        order_id=t(h, "OrderNumber"), customer_id=t(h, "BuyerId"), order_date=t(h, "OrderDate"),
        delivery_date=t(h, "DeliveryDate"), currency=t(h, "Currency"), stated_total=t(h, "TotalAmount"),
        lines=[ExtractedLine(sku=t(ln, "Sku"), description=t(ln, "Description"),
                             quantity=t(ln, "Quantity"), unit_price=t(ln, "UnitPrice"))
               for ln in root.iter("Line")],
    )
    return Document(source, "xml", text, structured=order)
