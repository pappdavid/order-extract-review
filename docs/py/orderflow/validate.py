"""Deterministic validation. Every failed rule becomes an Issue with a located source snippet;
an OrderRecord is only produced when no rule failed."""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from pydantic import ValidationError

from .models import SKU_PATTERN, ExtractedOrder, Issue, OrderLine, OrderRecord

DEFAULT_CUSTOMERS = Path(__file__).parent / "data" / "customers.csv"
SKU_RE = re.compile(SKU_PATTERN)
DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d", "%b %d, %Y", "%d %b %Y")
CENT = Decimal("0.01")
MAX_AMOUNT, MAX_QTY, MAX_DECIMALS = Decimal("1e9"), 1_000_000, 6  # keeps qty x price exact in Decimal's 28 digits
MONEY_RE = re.compile(r"(?:(?P<pre>[A-Z]{3})\s*)?(?P<num>[+-]?\d(?:[\d.,]*\d)?)(?:\s*(?P<post>[A-Z]{3}))?")
NO_REF = "(no source line: value missing or not located)"
RULES = ("required_field", "sku_format", "quantity_positive", "price_valid", "line_amount_matches",
         "total_matches", "currency_valid", "known_customer", "date_valid", "delivery_after_order")


def load_customers(path: Path = DEFAULT_CUSTOMERS) -> dict[str, str]:
    """Master data: columns customer_id and name, both non-blank, ids unique. Raises ValueError otherwise."""
    customers: dict[str, str] = {}
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh, strict=True)
            fieldnames = reader.fieldnames or []
            if not {"customer_id", "name"} <= set(fieldnames):
                raise ValueError(f"{path}: master data needs the columns customer_id and name")
            if len(fieldnames) != len(set(fieldnames)):
                raise ValueError(f"{path}: master data has duplicate column names")
            for row in reader:
                cid, name = (row.get("customer_id") or "").strip(), (row.get("name") or "").strip()
                if not cid or not name or None in row:
                    raise ValueError(f"{path} line {reader.line_num}: needs a non-blank customer_id and name and no extra cells")
                if cid in customers:
                    raise ValueError(f"{path} line {reader.line_num}: duplicate customer_id {cid!r}")
                customers[cid] = name
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(f"cannot read master data {path}: {exc}") from exc
    if not customers:
        raise ValueError(f"{path}: master data has no customers")
    return customers


def _grouped(sep: str) -> re.Pattern:
    return re.compile(r"[+-]?\d{1,3}(?:" + re.escape(sep) + r"\d{3})+")


def parse_money(raw: str | None) -> tuple[Decimal | None, str | None]:
    """Whole-token amount parser -> (value, currency marker). Accepts '1.149,00', '1,149.00', '9,50',
    'EUR 105.00', '-53.80 EUR'. Rejects trailing junk, exponents, bad grouping, two currency markers,
    magnitudes above 1e9, more than 6 decimal places, and the ambiguous '1,234' / '1.234'."""
    m = MONEY_RE.fullmatch((raw or "").strip())
    if not m or (m["pre"] and m["post"]):
        return None, None
    num = m["num"]
    seps = re.sub(r"[^.,]", "", num)
    if len(set(seps)) == 2:
        whole, frac = num.rsplit(seps[-1], 1)
        if seps[-1] in whole or not _grouped(seps[0]).fullmatch(whole):
            return None, None
        num = f"{whole.replace(seps[0], '')}.{frac}"
    elif len(seps) == 1:
        whole, frac = num.split(seps)
        if len(frac) == 3 and whole.lstrip("+-") != "0":
            return None, None
        num = f"{whole}.{frac}"
    elif seps:
        if not _grouped(seps[0]).fullmatch(num):
            return None, None
        num = num.replace(seps[0], "")
    value = Decimal(num)
    exponent = value.as_tuple().exponent
    assert isinstance(exponent, int)  # MONEY_RE admits only finite decimal values.
    if abs(value) > MAX_AMOUNT or -exponent > MAX_DECIMALS:
        return None, None
    return value, m["pre"] or m["post"]


def parse_amount(raw: str | None) -> Decimal | None:
    return parse_money(raw)[0]


def parse_date(raw: str | None) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime((raw or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


def validate(order: ExtractedOrder, refs: dict[str, str], customers: dict[str, str], source: str) -> tuple[OrderRecord | None, list[Issue]]:
    issues: list[Issue] = []

    def fail(rule: str, field: str, message: str, ref: str | None = None) -> None:
        issues.append(Issue(rule=rule, field=field, message=message, snippet=refs.get(ref or field, NO_REF)))

    for f in ("order_id", "customer_id", "order_date", "currency", "stated_total"):
        if getattr(order, f) is None:
            fail("required_field", f, f"{f} is missing")
    if not order.lines:
        fail("required_field", "lines", "no order lines found")
    cur = order.currency
    if cur is not None and not re.fullmatch(r"[A-Z]{3}", cur):
        fail("currency_valid", "currency", f"currency {cur!r} is not a 3-letter code like EUR")
    if order.customer_id and order.customer_id not in customers:
        fail("known_customer", "customer_id", f"customer {order.customer_id!r} is not in master data")

    dates: dict[str, date] = {}
    for f in ("order_date", "delivery_date"):
        raw = getattr(order, f)
        if raw:
            parsed_date = parse_date(raw)
            if parsed_date is None:
                fail("date_valid", f, f"cannot read date {raw!r}")
            else:
                dates[f] = parsed_date
    if len(dates) == 2 and dates["delivery_date"] < dates["order_date"]:
        fail("delivery_after_order", "delivery_date", f"delivery {dates['delivery_date']} is before order date {dates['order_date']}")

    stated, total_mark = parse_money(order.stated_total)
    marks = [("stated_total", "stated_total", total_mark)]
    lines: list[dict] = []
    computed, computable = Decimal(0), True
    for i, ln in enumerate(order.lines, 1):
        key = f"lines[{i}]"
        if ln.sku is None:
            fail("required_field", f"{key}.sku", "SKU is missing", key)
        elif not SKU_RE.fullmatch(ln.sku):
            fail("sku_format", f"{key}.sku", f"SKU {ln.sku!r} does not match AAA-0000", key)
        qty, qty_mark = parse_money(ln.quantity)
        if qty is None or qty_mark or qty <= 0 or qty > MAX_QTY or qty != qty.to_integral_value():
            fail("quantity_positive", f"{key}.quantity", f"quantity {ln.quantity!r} must be a whole number from 1 to {MAX_QTY}", key)
            qty = None
        price, price_mark = parse_money(ln.unit_price)
        marks.append((f"{key}.unit_price", key, price_mark))
        if price is None or price < 0:
            fail("price_valid", f"{key}.unit_price", f"unit price {ln.unit_price!r} is not a valid non-negative amount", key)
            price = None
        printed, printed_mark = parse_money(ln.line_amount)  # checked on its own, even if qty or price is bad
        if ln.line_amount is not None:
            marks.append((f"{key}.line_amount", key, printed_mark))
            if printed is None:
                fail("line_amount_matches", f"{key}.line_amount", f"cannot read printed amount {ln.line_amount!r}", key)
        if qty is None or price is None:  # arithmetic needs both operands; the bad one is already reported
            computable = False
            continue
        line_total = (qty * price).quantize(CENT, ROUND_HALF_UP)  # exact product, rounded once
        if printed is not None and printed != line_total:
            fail("line_amount_matches", f"{key}.line_amount", f"printed {ln.line_amount!r} != {qty} x {price} = {line_total}", key)
        computed += line_total
        lines.append(dict(sku=ln.sku, description=ln.description, quantity=int(qty), unit_price=price, line_total=line_total))

    for field, key, mark in marks:
        if mark and cur and mark != cur:
            fail("currency_valid", field, f"amount is marked {mark} but the order currency is {cur}", key)
    if order.stated_total is not None and stated is None:
        fail("total_matches", "stated_total", f"cannot read total {order.stated_total!r}")
    elif stated is not None and computable and stated != computed:
        fail("total_matches", "stated_total", f"stated total {stated} != sum of rounded line totals {computed}")

    if issues:
        return None, issues
    assert order.order_id is not None and order.customer_id is not None and cur is not None
    try:
        return OrderRecord(order_id=order.order_id, customer_id=order.customer_id, customer_name=customers[order.customer_id],
                           order_date=dates["order_date"], delivery_date=dates.get("delivery_date"), currency=cur,
                           total=computed, lines=[OrderLine(**ln) for ln in lines], source=source), []
    except ValidationError as exc:  # should be unreachable after the rules above; never crash the batch
        return None, [Issue(rule="record_invalid", field="record", message=exc.errors()[0]["msg"], snippet=NO_REF)]
