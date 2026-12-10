from decimal import Decimal

import pytest

from orderflow.models import ExtractedLine, ExtractedOrder
from orderflow.validate import RULES, parse_amount, parse_date, validate

TEXT = "PO: T-1\nCustomer: C-1001\n2 x ABC-1234 Widget @ 5.00\n1 x XYZ-0001 Gadget @ 2.50\nTotal: 12.50"


def good(**changes) -> ExtractedOrder:
    base = dict(order_id="T-1", customer_id="C-1001", order_date="2026-12-01", delivery_date="2026-12-05",
                currency="EUR", stated_total="12.50",
                lines=[ExtractedLine(sku="ABC-1234", description="Widget", quantity="2", unit_price="5.00"),
                       ExtractedLine(sku="XYZ-0001", description="Gadget", quantity="1", unit_price="2.50")])
    base.update(changes)
    return ExtractedOrder(**base)


def line(**changes) -> list[ExtractedLine]:
    first = dict(sku="ABC-1234", description="Widget", quantity="2", unit_price="5.00") | changes
    return [ExtractedLine(**first), ExtractedLine(sku="XYZ-0001", description="Gadget", quantity="1", unit_price="2.50")]


def rules_of(order, customers):
    record, issues = validate(order, TEXT, customers, "test")
    return record, {i.rule for i in issues}, issues


def test_valid_order_produces_record(customers):
    record, rules, _ = rules_of(good(), customers)
    assert rules == set()
    assert record.total == Decimal("12.50") and record.customer_name.startswith("Brightwater")
    assert [ln.line_total for ln in record.lines] == [Decimal("10.00"), Decimal("2.50")]


@pytest.mark.parametrize("field", ["order_id", "customer_id", "order_date", "currency", "stated_total"])
def test_required_header_fields(customers, field):
    record, rules, issues = rules_of(good(**{field: None}), customers)
    assert record is None and rules == {"required_field"}
    assert issues[0].field == field and issues[0].snippet == "(not found in source)"


def test_required_lines(customers):
    _, rules, issues = rules_of(good(lines=[], stated_total="0"), customers)
    assert rules == {"required_field"} and issues[0].field == "lines"


def test_required_sku(customers):
    _, rules, issues = rules_of(good(lines=line(sku=None)), customers)
    assert rules == {"required_field"} and issues[0].field == "lines[1].sku"


@pytest.mark.parametrize("sku", ["abc-1234", "AB-1234", "ABC1234", "ABC-12345", "ABCD-1234"])
def test_sku_format(customers, sku):
    _, rules, issues = rules_of(good(lines=line(sku=sku)), customers)
    assert rules == {"sku_format"} and sku in issues[0].message


@pytest.mark.parametrize("qty", ["0", "-1", "1.5", "two", None])
def test_quantity_positive(customers, qty):
    _, rules, _ = rules_of(good(lines=line(quantity=qty)), customers)
    assert "quantity_positive" in rules


@pytest.mark.parametrize("price", ["-1.00", "n/a", None])
def test_price_valid(customers, price):
    _, rules, _ = rules_of(good(lines=line(unit_price=price)), customers)
    assert "price_valid" in rules


def test_total_mismatch(customers):
    _, rules, issues = rules_of(good(stated_total="13.50"), customers)
    assert rules == {"total_matches"} and "12.50" in issues[0].message


def test_total_within_rounding_tolerance(customers):
    assert rules_of(good(stated_total="12.51"), customers)[1] == set()


def test_unreadable_total(customers):
    assert rules_of(good(stated_total="twelve"), customers)[1] == {"total_matches"}


def test_unknown_customer(customers):
    _, rules, issues = rules_of(good(customer_id="C-9999"), customers)
    assert rules == {"known_customer"} and "C-9999" in issues[0].message


@pytest.mark.parametrize("field", ["order_date", "delivery_date"])
def test_date_valid(customers, field):
    _, rules, issues = rules_of(good(**{field: "31.02.2026"}), customers)
    assert rules == {"date_valid"} and issues[0].field == field


def test_delivery_after_order(customers):
    assert rules_of(good(delivery_date="2026-11-30"), customers)[1] == {"delivery_after_order"}


def test_delivery_date_is_optional(customers):
    record, rules, _ = rules_of(good(delivery_date=None), customers)
    assert rules == set() and record.delivery_date is None


def test_snippet_points_at_source_line(customers):
    _, _, issues = rules_of(good(lines=line(quantity="0")), customers)
    assert issues[0].snippet == "2 x ABC-1234 Widget @ 5.00"


def test_every_rule_reports_all_failures_at_once(customers):
    bad = good(customer_id="C-0000", delivery_date="2026-01-01", stated_total="1",
               lines=line(sku="bad", quantity="0", unit_price="x"))
    assert rules_of(bad, customers)[1] == {"known_customer", "delivery_after_order", "sku_format",
                                           "quantity_positive", "price_valid"}
    assert len(RULES) == 8


@pytest.mark.parametrize("raw, expected", [
    ("1.149,00", "1149.00"), ("1,149.00", "1149.00"), ("9,50", "9.50"), ("EUR 105.00", "105.00"),
    ("1,234", "1234"), ("12", "12"), ("", None), (None, None), ("abc", None)])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == (Decimal(expected) if expected else None)


@pytest.mark.parametrize("raw", ["2026-12-01", "01.12.2026", "01/12/2026", "Dec 01, 2026", "01 Dec 2026"])
def test_parse_date_formats(raw):
    assert parse_date(raw).isoformat() == "2026-12-01"
