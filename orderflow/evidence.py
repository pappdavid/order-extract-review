"""Source evidence for free-text extraction. Every extracted value must appear verbatim (as a whole
token) in the document, and every line item must match its own source line containing all of its
values. This is what stops a model from quietly producing a tidy order the document does not support,
and it is where the line-numbered snippets in exceptions.json come from."""

from __future__ import annotations

import re

from .models import ExtractedOrder, Issue

HEADER_FIELDS = ("order_id", "customer_id", "order_date", "delivery_date", "currency", "stated_total")
NO_SOURCE = "(no source line contains this value)"


def _token(value: str) -> re.Pattern:
    return re.compile(r"(?<![\w.,])" + re.escape(value) + r"(?!\w|[.,]\d)")


def locate(order: ExtractedOrder, text: str) -> tuple[dict[str, str], list[Issue]]:
    """Return (refs, issues). Quoted email lines ('>') are not valid evidence."""
    numbered = [(n, ln.strip()) for n, ln in enumerate(text.splitlines(), 1) if ln.strip() and not ln.lstrip().startswith(">")]
    refs: dict[str, str] = {}
    issues: list[Issue] = []
    for f in HEADER_FIELDS:
        value = getattr(order, f)
        if value is None:
            continue
        hits = [(n, ln) for n, ln in numbered if _token(value).search(ln)]
        if not hits:
            issues.append(Issue(rule="unsupported_by_source", field=f, message=f"{value!r} does not appear in the document",
                                snippet=NO_SOURCE))
            continue
        also = f" (value also on line(s) {', '.join(str(n) for n, _ in hits[1:])})" if len(hits) > 1 else ""
        refs[f] = f"line {hits[0][0]}: {hits[0][1]}{also}"
    used: set[int] = set()
    for i, ln in enumerate(order.lines, 1):
        values = [v for v in (ln.sku, ln.description, ln.quantity, ln.unit_price, ln.line_amount) if v is not None]
        hit = next(((n, s) for n, s in numbered if n not in used and all(_token(v).search(s) for v in values)), None)
        if hit is None:
            issues.append(Issue(rule="unsupported_by_source", field=f"lines[{i}]",
                                message=f"no single source line contains all of {values}", snippet=NO_SOURCE))
            continue
        used.add(hit[0])
        refs[f"lines[{i}]"] = f"line {hit[0]}: {hit[1]}"
    return refs, issues
