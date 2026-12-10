"""Parse step: files -> Documents. CSV and XML are mapped to fields here, with exact source
locations; free text (email, extracted PDF text) is left for the extraction model."""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .models import ExtractedLine, ExtractedOrder, Issue

SUFFIXES = {".txt", ".csv", ".xml"}  # plain-text exports only; no MIME/.eml decoding

# The one CSV layout supported (samples/erp_export.csv) and the one XML layout (samples/edi_order.xml).
CSV_HEADER = {"order_id": "order_ref", "customer_id": "customer_no", "order_date": "order_date",
              "delivery_date": "delivery_date", "currency": "currency", "stated_total": "order_total"}
CSV_LINE = {"sku": "sku", "description": "description", "quantity": "qty", "unit_price": "unit_price"}
XML_HEADER = {"order_id": "OrderNumber", "customer_id": "BuyerId", "order_date": "OrderDate",
              "delivery_date": "DeliveryDate", "currency": "Currency", "stated_total": "TotalAmount"}
XML_LINE = {"sku": "Sku", "description": "Description", "quantity": "Quantity", "unit_price": "UnitPrice"}


@dataclass
class Document:
    source: str
    kind: str  # email | pdf_text | csv | xml
    text: str
    structured: ExtractedOrder | None = None
    refs: dict[str, str] = field(default_factory=dict)  # "order_id" / "lines[2]" -> located source text
    issues: list[Issue] = field(default_factory=list)  # problems found while parsing (header conflicts)
    error: str | None = None


def load_documents(path: Path) -> list[Document]:
    path = Path(path)
    if path.is_file() and path.suffix.lower() not in SUFFIXES:
        raise ValueError(f"{path.name}: unsupported file type (supported: {', '.join(sorted(SUFFIXES))})")
    files = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in SUFFIXES) if path.is_dir() else [path]
    return [doc for f in files for doc in parse_file(f)]


def parse_file(path: Path) -> list[Document]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    suffix, source = path.suffix.lower(), str(path)
    if suffix == ".csv":
        return parse_csv(text, source)
    if suffix == ".xml":
        return [parse_xml(text, source)]
    kind = "email" if re.search(r"^(From|Subject):", text, re.M) else "pdf_text"
    return [Document(source, kind, text)]


def parse_csv(text: str, source: str) -> list[Document]:
    """One Document per order_ref. Rejects the whole file on layout errors; flags rows that disagree."""
    raw = text.splitlines()
    if not raw:
        return [Document(source, "csv", text, error="empty file")]
    reader = csv.reader(io.StringIO(text), delimiter=";" if raw[0].count(";") > raw[0].count(",") else ",", strict=True)
    expected = list(CSV_HEADER.values()) + list(CSV_LINE.values())
    groups: dict[str, list[tuple[dict, str]]] = {}
    try:
        header = [h.strip() for h in next(reader)]
        if sorted(header) != sorted(expected):
            return [Document(source, "csv", text, error=f"header must be exactly: {', '.join(expected)}")]
        prev = reader.line_num
        for row in reader:
            start, prev = prev + 1, reader.line_num
            if not any(c.strip() for c in row):
                continue
            if len(row) != len(header):
                return [Document(source, "csv", text, error=f"line {start}: expected {len(header)} cells, got {len(row)}")]
            loc = f"line {start}" if start == prev else f"lines {start}-{prev}"
            rec = dict(zip(header, row))
            groups.setdefault(rec["order_ref"].strip(), []).append((rec, f"{loc}: " + "\n".join(raw[start - 1:prev])))
    except csv.Error as exc:
        return [Document(source, "csv", text, error=f"line {reader.line_num}: {exc}")]
    if not groups:
        return [Document(source, "csv", text, error="no data rows")]
    docs = []
    for ref, rows in groups.items():
        values, issues = {}, []
        for f, col in CSV_HEADER.items():
            seen: dict[str, str] = {}
            for rec, loc in rows:
                seen.setdefault(rec[col].strip(), loc)
            if len(seen) > 1:
                issues.append(Issue(rule="header_conflict", field=f, message=f"rows of one order disagree on {col}: {sorted(seen)}",
                                    snippet="\n".join(seen.values())))
            values[f] = next(iter(seen))
        order = ExtractedOrder(**values, lines=[ExtractedLine(**{f: rec[c] for f, c in CSV_LINE.items()}, line_amount=None)
                                                for rec, _ in rows])
        refs = dict.fromkeys(CSV_HEADER, rows[0][1]) | {f"lines[{i}]": loc for i, (_, loc) in enumerate(rows, 1)}
        docs.append(Document(f"{source}#{ref or '?'}", "csv", "\n".join(loc for _, loc in rows), order, refs, issues))
    return docs


def _xml(el: ET.Element) -> str:
    return re.sub(r">\s+<", "><", ET.tostring(el, encoding="unicode").strip())


def _xml_fields(el: ET.Element, mapping: dict[str, str], where: str) -> tuple[dict, dict]:
    tags = [c.tag for c in el]
    bad = [t for t in tags if t not in mapping.values() or tags.count(t) > 1]
    if bad:
        raise ValueError(f"unexpected or repeated <{bad[0]}> in {where}")
    found = {f: el.find(tag) for f, tag in mapping.items()}
    return ({f: e.text if e is not None else None for f, e in found.items()},
            {f: f"{where}/{e.tag}: {_xml(e)}" for f, e in found.items() if e is not None})


def parse_xml(text: str, source: str) -> Document:
    def error(msg: str) -> Document:
        return Document(source, "xml", text, error=msg)

    if "<!DOCTYPE" in text.upper():
        return error("DOCTYPE/entities are not accepted")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return error(f"malformed XML: {exc}")
    if root.tag != "PurchaseOrder":
        return error(f"root element is <{root.tag}>, expected <PurchaseOrder>")
    if sorted(c.tag for c in root) != ["Header", "Lines"]:
        return error("<PurchaseOrder> must contain exactly one <Header> and one <Lines>")
    lines_el = root.find("Lines")
    if any(c.tag != "Line" for c in lines_el) or len(lines_el) != len(list(root.iter("Line"))):
        return error("<Line> elements must sit directly under <Lines>, and <Lines> may contain nothing else")
    try:
        header, refs = _xml_fields(root.find("Header"), XML_HEADER, "Header")
        lines = []
        for i, ln in enumerate(lines_el, 1):
            values, _ = _xml_fields(ln, XML_LINE, f"Lines/Line[{i}]")
            lines.append(ExtractedLine(**values, line_amount=None))
            refs[f"lines[{i}]"] = f"Lines/Line[{i}]: {_xml(ln)}"
    except ValueError as exc:
        return error(str(exc))
    return Document(source, "xml", text, ExtractedOrder(**header, lines=lines), refs)
