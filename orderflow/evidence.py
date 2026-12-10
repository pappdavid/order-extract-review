"""Source evidence for free-text extraction. Every extracted value must appear in the document as a
complete token: amounts and quantities must equal a whole amount token, sign and currency code included,
so '53.80' is not evidence for '-53.80 EUR' and '8.90' is not evidence for '8.90 USD'. Each line item must
match its own source line, and any number on that line that no extracted field accounts for (such as a
printed line amount the extractor left out) is flagged. This stops an extractor, especially a model, from
quietly producing an order the document does not support. It is also where free-text snippets come from."""

from __future__ import annotations

import re
from collections.abc import Iterator

from .models import ExtractedOrder, Issue
from .extractors import ITEM_CANDIDATE, MAX_LINE_LENGTH, header_hits, parse_item

HEADER_FIELDS = ("order_id", "customer_id", "order_date", "delivery_date", "currency", "stated_total")
LINE_FIELDS = ("sku", "description", "quantity", "unit_price", "line_amount")  # text fields first
AMOUNT_FIELDS = {"stated_total", "quantity", "unit_price", "line_amount"}
NO_SOURCE = "(no source line contains this value)"
_EDGE_BEFORE, _EDGE_AFTER = r"(?<![\w.,/+-])", r"(?!\w|[.,/-]\w)"
AMOUNT_TOKEN = re.compile(_EDGE_BEFORE + r"(?:[A-Z]{3}[ \t]*)?[+-]?\d(?:[\d.,]*\d)?(?:[ \t]*[A-Z]{3}(?!\w))?" + _EDGE_AFTER)


def _norm(s: str) -> str:
    return " ".join(s.split())


def _amount_tokens(line: str, taken: list[tuple[int, int]]) -> Iterator[re.Match[str]]:
    """Tokenize remaining spans so a description suffix cannot become a currency prefix."""
    start = 0
    for a, b in sorted(taken) + [(len(line), len(line))]:
        yield from AMOUNT_TOKEN.finditer(line, start, a)
        start = b


def _spans(line: str, field: str, value: str, taken: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if field in AMOUNT_FIELDS:
        found = [m.span() for m in _amount_tokens(line, taken) if _norm(m.group()) == _norm(value)]
    else:
        found = [m.span() for m in re.finditer(_EDGE_BEFORE + re.escape(value) + _EDGE_AFTER, line)]
    return [s for s in found if not any(a < s[1] and s[0] < b for a, b in taken)]


def locate(order: ExtractedOrder, lines: list[tuple[int, str]]) -> tuple[dict[str, str], list[Issue]]:
    """Return (refs, issues) for (line number, text) pairs. Quoted email lines ('>') are not valid evidence."""
    numbered = [(n, ln.strip()) for n, ln in lines if ln.strip() and not ln.lstrip().startswith(">")]
    refs: dict[str, str] = {}
    issues: list[Issue] = []
    oversized = [(n, ln) for n, ln in numbered if len(ln) > MAX_LINE_LENGTH]
    for n, ln in oversized:
        issues.append(Issue(rule="source_line_too_long", field="document",
                            message=f"source line exceeds {MAX_LINE_LENGTH} characters; unsupported layout",
                            snippet=f"line {n}: {ln[:240]}"))
    numbered = [(n, ln) for n, ln in numbered if len(ln) <= MAX_LINE_LENGTH]
    labelled = header_hits(numbered)
    for f in HEADER_FIELDS:
        value = getattr(order, f)
        for n, expected, ln in labelled[f]:
            if value is None or _norm(value) != _norm(expected):
                issues.append(Issue(rule="header_value_mismatch", field=f,
                                    message=f"extracted {value!r} does not match the complete labelled value {expected!r}",
                                    snippet=f"line {n}: {ln}"))
        if value is None:
            continue
        hits = [(n, ln) for n, ln in numbered if _spans(ln, f, value, [])]
        if not hits:
            issues.append(Issue(rule="unsupported_by_source", field=f, message=f"{value!r} does not appear in the document as a complete value",
                                snippet=NO_SOURCE))
            continue
        also = f" (value also on line(s) {', '.join(str(n) for n, _ in hits[1:])})" if len(hits) > 1 else ""
        refs[f] = f"line {hits[0][0]}: {hits[0][1]}{also}"
    used: set[int] = set()
    for i, item in enumerate(order.lines, 1):
        values = [(f, getattr(item, f)) for f in LINE_FIELDS if getattr(item, f) is not None]
        for n, ln in numbered:
            if n in used:
                continue
            taken: list[tuple[int, int]] = []
            for f, v in values:
                if not (spans := _spans(ln, f, v, taken)):
                    break
                taken.append(spans[0])
            else:
                used.add(n)
                refs[f"lines[{i}]"] = f"line {n}: {ln}"
                unmapped = [m.group() for m in _amount_tokens(ln, taken)]
                source_item = parse_item(ln)
                misplaced = [f for f in ("quantity", "unit_price", "line_amount")
                             if source_item is not None and getattr(source_item, f) is not None
                             and _norm(getattr(source_item, f)) != _norm(getattr(item, f) or "")]
                if unmapped or misplaced:
                    issues.append(Issue(rule="unmapped_source_value", field=f"lines[{i}]", snippet=refs[f"lines[{i}]"],
                                        message=f"source values not mapped to their numeric fields: {unmapped or misplaced}"))
                break
        else:
            issues.append(Issue(rule="unsupported_by_source", field=f"lines[{i}]",
                                message=f"no single source line contains all of {[v for _, v in values]} as complete values", snippet=NO_SOURCE))
    for n, ln in numbered:
        if n not in used and ITEM_CANDIDATE.match(ln):
            issues.append(Issue(rule="unmapped_source_line", field="lines",
                                message="item-like source line was not extracted; check its layout and values",
                                snippet=f"line {n}: {ln}"))
    return refs, issues
