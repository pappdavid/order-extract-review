"""Deterministic validation. Every failed rule becomes an Issue with a source snippet;
an OrderRecord is only produced when no rule failed."""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import ExtractedOrder, Issue, OrderLine, OrderRecord

DEFAULT_CUSTOMERS = Path(__file__).parent / "data" / "customers.csv"
SKU_RE = re.compile(r"^[A-Z]{3}-\d{4}$")
DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d", "%b %d, %Y", "%d %b %Y")
TOLERANCE = Decimal("0.01")
RULES = ("required_field", "sku_format", "quantity_positive", "price_valid", "total_matches",
         "known_customer", "date_valid", "delivery_after_order")


def load_customers(path: Path = DEFAULT_CUSTOMERS) -> dict[str, str]:
    with open(path, newline="", encoding="utf-8") as fh:
        return {row["customer_id"].strip(): row["name"].strip() for row in csv.DictReader(fh)}


def parse_amount(raw: str | None) -> Decimal | None:
    """'1.149,00' / '1,149.00' / '9,50' / 'EUR 105.00' -> Decimal. A lone comma followed by
    exactly three digits is read as a thousands separator."""
    if raw is None:
        return None
    s = re.sub(r"[^\d,.\-]", "", str(raw))
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", "") if len(s.rpartition(",")[2]) == 3 else s.replace(",", ".")
    try:
        return Decimal(s) if s else None
    except InvalidOperation:
        return None


def parse_date(raw: str | None) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime((raw or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


def find_snippet(text: str, needle: str | None) -> str:
    if needle:
        for line in text.splitlines():
            if needle in line:
                return line.strip()[:240]
    return "(not found in source)"


def validate(order: ExtractedOrder, text: str, customers: dict[str, str], source: str) -> tuple[OrderRecord | None, list[Issue]]:
    issues: list[Issue] = []

    def fail(rule: str, field: str, message: str, needle: str | None = None) -> None:
        issues.append(Issue(rule=rule, field=field, message=message, snippet=find_snippet(text, needle)))

    for f in ("order_id", "customer_id", "order_date", "currency", "stated_total"):
        if not getattr(order, f):
            fail("required_field", f, f"{f} is missing")
    if not order.lines:
        fail("required_field", "lines", "no order lines found")
    if order.customer_id and order.customer_id not in customers:
        fail("known_customer", "customer_id", f"customer {order.customer_id!r} is not in master data", order.customer_id)

    dates: dict[str, date] = {}
    for f in ("order_date", "delivery_date"):
        raw = getattr(order, f)
        if raw and (d := parse_date(raw)) is None:
            fail("date_valid", f, f"cannot read date {raw!r}", raw)
        elif raw:
            dates[f] = d
    if len(dates) == 2 and dates["delivery_date"] < dates["order_date"]:
        fail("delivery_after_order", "delivery_date",
             f"delivery {dates['delivery_date']} is before order date {dates['order_date']}", order.delivery_date)

    lines: list[OrderLine] = []
    computed, computable = Decimal(0), True
    for i, ln in enumerate(order.lines, 1):
        where, needle = f"lines[{i}]", ln.sku or ln.description
        if not ln.sku:
            fail("required_field", f"{where}.sku", "SKU is missing", needle)
        elif not SKU_RE.match(ln.sku):
            fail("sku_format", f"{where}.sku", f"SKU {ln.sku!r} does not match AAA-0000", needle)
        qty, price = parse_amount(ln.quantity), parse_amount(ln.unit_price)
        if qty is None or qty <= 0 or qty != qty.to_integral_value():
            fail("quantity_positive", f"{where}.quantity", f"quantity {ln.quantity!r} must be a whole number above 0", needle)
        if price is None or price < 0:
            fail("price_valid", f"{where}.unit_price", f"unit price {ln.unit_price!r} is not a valid amount", needle)
        if qty is None or price is None:
            computable = False
            continue
        line_total = (qty * price).quantize(TOLERANCE)
        computed += line_total
        if not issues:
            lines.append(OrderLine(sku=ln.sku, description=ln.description, quantity=int(qty),
                                   unit_price=price, line_total=line_total))

    stated = parse_amount(order.stated_total)
    if order.stated_total and stated is None:
        fail("total_matches", "stated_total", f"cannot read total {order.stated_total!r}", order.stated_total)
    elif stated is not None and computable and abs(stated - computed) > TOLERANCE:
        fail("total_matches", "stated_total", f"stated total {stated} != sum of lines {computed}", order.stated_total)

    if issues:
        return None, issues
    return OrderRecord(order_id=order.order_id, customer_id=order.customer_id, customer_name=customers[order.customer_id],
                       order_date=dates["order_date"], delivery_date=dates.get("delivery_date"),
                       currency=order.currency, total=stated, lines=lines, source=source), []
