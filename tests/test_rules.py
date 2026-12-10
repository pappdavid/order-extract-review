from decimal import Decimal

import pytest

from orderflow.models import ExtractedLine, ExtractedOrder
from orderflow.validate import NO_REF, RULES, parse_amount, parse_date, parse_money, validate

REFS = {"order_id": "line 1: PO: T-1", "lines[1]": "line 3: 2 x ABC-1234 Widget @ 5.00",
        "lines[2]": "line 4: 1 x XYZ-0001 Gadget @ 2.50"}


def L(sku="ABC-1234", description="Widget", quantity="2", unit_price="5.00", line_amount=None) -> ExtractedLine:
    return ExtractedLine(sku=sku, description=description, quantity=quantity, unit_price=unit_price, line_amount=line_amount)


def good(**changes) -> ExtractedOrder:
    base = dict(order_id="T-1", customer_id="C-1001", order_date="2026-12-01", delivery_date="2026-12-05",
                currency="EUR", stated_total="12.50", lines=[L(), L("XYZ-0001", "Gadget", "1", "2.50")])
    return ExtractedOrder(**(base | changes))


def first_line(**changes) -> list[ExtractedLine]:
    return [L(**changes), L("XYZ-0001", "Gadget", "1", "2.50")]


def run(order, customers):
    record, issues = validate(order, REFS, customers, "test")
    return record, {i.rule for i in issues}, issues


def test_valid_order_produces_record(customers):
    record, rules, _ = run(good(), customers)
    assert rules == set()
    assert record.total == Decimal("12.50") and record.customer_name.startswith("Brightwater")
    assert [ln.line_total for ln in record.lines] == [Decimal("10.00"), Decimal("2.50")]


@pytest.mark.parametrize("field", ["order_id", "customer_id", "order_date", "currency", "stated_total"])
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_required_header_fields(customers, field, blank):
    record, rules, issues = run(good(**{field: blank}), customers)
    assert record is None and rules == {"required_field"} and issues[0].field == field


def test_required_lines(customers):
    _, rules, issues = run(good(lines=[], stated_total="0"), customers)
    assert rules == {"required_field"} and issues[0].field == "lines" and issues[0].snippet == NO_REF


def test_required_sku(customers):
    _, rules, issues = run(good(lines=first_line(sku=" ")), customers)
    assert rules == {"required_field"} and issues[0].field == "lines[1].sku"


@pytest.mark.parametrize("sku", ["abc-1234", "AB-1234", "ABC1234", "ABC-12345", "ABCD-1234", "ABC-123١"])
def test_sku_format(customers, sku):
    _, rules, issues = run(good(lines=first_line(sku=sku)), customers)
    assert rules == {"sku_format"} and sku in issues[0].message


@pytest.mark.parametrize("qty", ["0", "-1", "1.5", "two", None, "2 EUR", "2000000"])
def test_quantity_positive(customers, qty):
    assert "quantity_positive" in run(good(lines=first_line(quantity=qty)), customers)[1]


@pytest.mark.parametrize("price", ["-1.00", "n/a", None, "8.90abc", "1e3", "5,000", "99999999999"])
def test_price_valid(customers, price):
    assert "price_valid" in run(good(lines=first_line(unit_price=price)), customers)[1]


def test_line_amount_matches(customers):
    assert run(good(lines=first_line(line_amount="10.00")), customers)[1] == set()
    _, rules, issues = run(good(lines=first_line(line_amount="11.00")), customers)
    assert rules == {"line_amount_matches"} and issues[0].snippet == REFS["lines[1]"]


def test_total_mismatch(customers):
    _, rules, issues = run(good(stated_total="13.50"), customers)
    assert rules == {"total_matches"} and "12.50" in issues[0].message


@pytest.mark.parametrize("total", ["12.51", "12.49", "-12.50"])
def test_total_must_match_to_the_cent(customers, total):
    assert run(good(stated_total=total), customers)[1] == {"total_matches"}


@pytest.mark.parametrize("total", ["twelve", "12.50.00", "12,500"])
def test_unreadable_total(customers, total):
    assert run(good(stated_total=total), customers)[1] == {"total_matches"}


def test_fractional_cent_lines_round_half_up_before_summing(customers):
    lines = [L("ABC-1234", "Clip", "3", "0.125"), L("XYZ-0001", "Pin", "1", "0.005")]  # 0.375 -> 0.38, 0.005 -> 0.01
    record, rules, _ = run(good(lines=lines, stated_total="0.39"), customers)
    assert rules == set() and record.total == Decimal("0.39")
    assert [ln.line_total for ln in record.lines] == [Decimal("0.38"), Decimal("0.01")]
    assert run(good(lines=lines, stated_total="0.38"), customers)[1] == {"total_matches"}


@pytest.mark.parametrize("currency", ["euro", "Eur", "EU", "EURO"])
def test_currency_format(customers, currency):
    assert run(good(currency=currency), customers)[1] == {"currency_valid"}


def test_currency_markers_must_agree(customers):
    assert run(good(stated_total="12.50 EUR", lines=first_line(unit_price="EUR 5.00")), customers)[1] == set()
    _, rules, issues = run(good(lines=first_line(unit_price="5.00 USD")), customers)
    assert rules == {"currency_valid"} and issues[0].field == "lines[1].unit_price"
    assert run(good(stated_total="12.50 USD"), customers)[1] == {"currency_valid"}


def test_unknown_customer(customers):
    _, rules, issues = run(good(customer_id="C-9999"), customers)
    assert rules == {"known_customer"} and "C-9999" in issues[0].message


@pytest.mark.parametrize("field", ["order_date", "delivery_date"])
def test_date_valid(customers, field):
    _, rules, issues = run(good(**{field: "31.02.2026"}), customers)
    assert rules == {"date_valid"} and issues[0].field == field


def test_delivery_after_order(customers):
    assert run(good(delivery_date="2026-11-30"), customers)[1] == {"delivery_after_order"}


def test_delivery_date_is_optional(customers):
    record, rules, _ = run(good(delivery_date=None), customers)
    assert rules == set() and record.delivery_date is None


def test_snippets_come_from_refs_not_text_search(customers):
    _, _, issues = run(good(customer_id=None, lines=first_line(sku="XYZ-0001", quantity="0")), customers)
    by_field = {i.field: i.snippet for i in issues}
    assert by_field["lines[1].quantity"] == REFS["lines[1]"]  # the line's own ref, though its SKU also appears on line 4
    assert by_field["customer_id"] == NO_REF


def test_every_rule_reports_all_failures_at_once(customers):
    bad = good(customer_id="C-0000", delivery_date="2026-01-01", stated_total="1",
               lines=first_line(sku="bad", quantity="0", unit_price="x"))
    assert run(bad, customers)[1] == {"known_customer", "delivery_after_order", "sku_format", "quantity_positive", "price_valid"}
    assert len(RULES) == 10


@pytest.mark.parametrize("raw, expected", [
    ("1.149,00", "1149.00"), ("1,149.00", "1149.00"), ("9,50", "9.50"), ("EUR 105.00", "105.00"),
    ("EUR    105.00", "105.00"), ("-53.80 EUR", "-53.80"), ("1.234.567", "1234567"), ("0,125", "0.125"), ("12", "12"),
    ("1,234", None), ("1.234", None), ("8.90abc", None), ("1e3", None), ("1,2,3", None), ("1.2,3.4", None),
    ("EUR 5 USD", None), ("eur 5", None), ("", None), (None, None), ("1000000001", None)])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == (Decimal(expected) if expected else None)


def test_parse_money_keeps_currency_marker():
    assert parse_money("EUR 105.00") == (Decimal("105.00"), "EUR") and parse_money("8.90") == (Decimal("8.90"), None)


@pytest.mark.parametrize("raw", ["2026-12-01", "01.12.2026", "01/12/2026", "Dec 01, 2026", "01 Dec 2026"])
def test_parse_date_formats(raw):
    assert parse_date(raw).isoformat() == "2026-12-01"
