import json

import pytest

from orderflow.extractors import RuleExtractor
from orderflow.parsers import Document, load_documents, parse_csv
from orderflow.pipeline import process_document, process_path, write_outputs

from .conftest import SAMPLES

EMAIL = (SAMPLES / "email_order.txt").read_text()
PDF = (SAMPLES / "pdf_extract_po.txt").read_text()
CSV = (SAMPLES / "erp_export.csv").read_text()
XML = (SAMPLES / "edi_order.xml").read_text()
CSV_HEAD = CSV.splitlines()[0]


@pytest.fixture(scope="module")
def results():
    return {r.source.split("/")[-1]: r for r in process_path(SAMPLES)}


def rules(result):
    return sorted({i.rule for i in result.issues})


def run_text(text, customers, kind="email"):
    return process_document(Document("doc.txt", kind, text), RuleExtractor(), customers)


def run_files(tmp_path, customers, **files):
    for name, text in files.items():
        (tmp_path / name.replace("_", ".", 1) if "_" in name else tmp_path / name).write_text(text)
    return {r.source.split("/")[-1]: r for r in process_path(tmp_path, RuleExtractor(), customers)}


# --- the four bundled samples ---------------------------------------------------------------

def test_sample_folder_yields_five_orders(results):
    assert sorted(results) == ["edi_order.xml", "email_order.txt", "erp_export.csv#SO-24-1187",
                               "erp_export.csv#SO-24-1188", "pdf_extract_po.txt"]


def test_email_is_accepted_and_ignores_quoted_reply(results):
    r = results["email_order.txt"]
    assert r.kind == "email" and r.extractor == "rule" and r.status == "accepted"
    assert [(ln.sku, ln.quantity) for ln in r.record.lines] == [("NTR-1002", 2), ("TAP-0450", 10), ("KNF-0007", 1)]
    assert str(r.record.total) == "53.80" and r.record.currency == "EUR" and r.record.order_date.isoformat() == "2026-11-30"


def test_csv_clean_order_is_accepted_with_decimal_commas(results):
    r = results["erp_export.csv#SO-24-1187"]
    assert r.status == "accepted" and str(r.record.total) == "1149.00" and r.record.customer_id == "C-1003"


def test_csv_bad_order_goes_to_review_with_row_locations(results):
    r = results["erp_export.csv#SO-24-1188"]
    assert r.status == "review" and r.record is None
    assert rules(r) == ["delivery_after_order", "quantity_positive", "sku_format"]
    assert all(i.snippet.startswith("line 4: SO-24-1188;") and "lbl-77" in i.snippet for i in r.issues)


def test_xml_unknown_customer_and_total_mismatch(results):
    r = results["edi_order.xml"]
    assert rules(r) == ["known_customer", "total_matches"]
    assert {i.rule: i.snippet for i in r.issues} == {"known_customer": "Header/BuyerId: <BuyerId>C-1099</BuyerId>",
                                                     "total_matches": "Header/TotalAmount: <TotalAmount>1450.00</TotalAmount>"}


def test_pdf_text_is_extracted_but_held_for_injection(results):
    r = results["pdf_extract_po.txt"]
    assert r.kind == "pdf_text" and r.status == "review" and rules(r) == ["prompt_injection"]
    assert [(ln.sku, ln.line_amount) for ln in r.order.lines] == [("BLT-0816", "60.00"), ("NUT-0008", "25.00"), ("WSH-0008", "20.00")]
    assert r.order.currency == "EUR" and r.order.delivery_date == "2026-12-15"


def test_outputs_split_records_and_exceptions(results, tmp_path):
    rec_path, exc_path = write_outputs(list(results.values()), tmp_path)
    records, exceptions = json.loads(rec_path.read_text()), json.loads(exc_path.read_text())
    assert sorted(r["order_id"] for r in records) == ["BW-55102", "SO-24-1187"]
    assert sorted(e["order_id"] for e in exceptions) == ["HH-2026-0412", "KL-88013", "SO-24-1188"]
    for e in exceptions:
        assert e["issues"] and all(i["rule"] and i["snippet"] for i in e["issues"])


# --- amounts and currency, end to end (OE-05, OE-06, OE-12) -----------------------------------

@pytest.mark.parametrize("old, new, rule", [
    ("Total: 53.80 EUR", "Total: -53.80 EUR", "total_matches"),
    ("@ 8.90 EUR", "@ 8.90abc EUR", "price_valid"),
    ("@ 8.90 EUR", "@ 8.90 EUR each", "price_valid"),
    ("  2 x NTR-1002", "  1.5 x NTR-1002", "quantity_positive"),
    ("@ 8.90 EUR", "@ 8.90 USD", "currency_valid"),
    ("Total: 53.80 EUR", "Total: 53.80 USD", "currency_valid"),
    ("Total: 53.80 EUR", "Total: 53.80", "required_field"),  # no explicit or marked currency: not guessed
])
def test_email_variants_that_would_otherwise_reconcile_go_to_review(customers, old, new, rule):
    assert old in EMAIL
    r = run_text(EMAIL.replace(old, new, 1), customers)
    assert r.status == "review" and rule in rules(r)


def test_wrong_printed_line_amount_in_pdf_table(customers):
    clean = PDF.split("SYSTEM NOTE")[0]
    assert run_text(clean, customers, "pdf_text").status == "accepted"
    assert clean.count("25.00") == 1
    r = run_text(clean.replace("25.00", "35.00"), customers, "pdf_text")  # stated total still equals qty x price sums
    assert rules(r) == ["line_amount_matches"] and r.issues[0].snippet.startswith("line 13: NUT-0008")


def test_repeated_sku_points_at_its_own_line(customers):
    text = EMAIL.replace("  1 x KNF-0007   Safety cutter                    @ 14.50 EUR",
                         "  0 x NTR-1002   Nitrile gloves L, box of 100     @ 8.90 EUR").replace("53.80", "39.30")
    r = run_text(text, customers)
    (issue,) = r.issues
    assert issue.rule == "quantity_positive" and issue.snippet.startswith("line 17: 0 x NTR-1002")


# --- CSV structure (OE-02, OE-03, OE-10) ------------------------------------------------------

@pytest.mark.parametrize("text, error", [
    (CSV + "SO-24-1189;C-1001;03.12.2026;;EUR;TAP-0450;Tape;1;2,15;2,15;EXTRA\n", "line 6: expected 10 cells, got 11"),
    (CSV_HEAD + "\n", "no data rows"),
    ("", "empty file"),
    ("a;b;c\n1;2;3\n", "header must be exactly"),
    (CSV_HEAD + '\nX;C-1001;01.12.2026;;EUR;ABC-1234;"unterminated;1;1,00;1,00\n', "line"),
])
def test_malformed_csv_is_reported_not_crashed(text, error):
    (doc,) = parse_csv(text, "x.csv")
    assert doc.error and error in doc.error


def test_malformed_csv_does_not_stop_neighbouring_files(tmp_path, customers):
    out = run_files(tmp_path, customers, **{"a_csv": CSV + "X;C-1001;1;2;3;4;5;6;7;8;9\n", "b_txt": EMAIL, "c_csv": CSV_HEAD + "\n"})
    assert out["a.csv"].status == "review" and rules(out["a.csv"]) == ["parse_failed"]
    assert out["c.csv"].status == "review" and rules(out["c.csv"]) == ["parse_failed"]
    assert out["b.txt"].status == "accepted"


@pytest.mark.parametrize("column, value", [("customer_no", "C-1001"), ("currency", "USD"), ("order_total", "1.150,00"),
                                           ("order_date", "04.12.2026")])
def test_rows_of_one_order_must_agree(customers, column, value):
    header = CSV_HEAD.split(";")
    rows = [line.split(";") for line in CSV.splitlines()[1:3]]
    rows[1][header.index(column)] = value
    (doc,) = parse_csv("\n".join([CSV_HEAD] + [";".join(r) for r in rows]), "x.csv")
    r = process_document(doc, RuleExtractor(), customers)
    conflict = next(i for i in r.issues if i.rule == "header_conflict")
    assert r.status == "review" and "line 2:" in conflict.snippet and "line 3:" in conflict.snippet


def test_quoted_csv_field_keeps_raw_source_row(customers):
    row = 'Q-1;C-1001;01.12.2026;;EUR;ABC-1234;"Bolt; zinc, ""M8""";2;1,00;2,00'
    (doc,) = parse_csv(CSV_HEAD + "\n" + row + "\n", "x.csv")
    r = process_document(doc, RuleExtractor(), customers)
    assert r.status == "accepted" and r.record.lines[0].description == 'Bolt; zinc, "M8"'
    assert doc.refs["lines[1]"] == "line 2: " + row


# --- XML structure (OE-11) --------------------------------------------------------------------

@pytest.mark.parametrize("old, new, error", [
    ("PurchaseOrder>", "NotAnOrder>", "root element"),
    ("<Lines>", "<AuditHistory>", "exactly one <Header> and one <Lines>"),
    ("</Lines>", "</Lines><Lines><Line><Sku>ABC-1234</Sku></Line></Lines>", "exactly one"),
    ("</Header>", "<Line><Sku>ABC-1234</Sku></Line></Header>", "<Line> elements"),
    ("<Currency>EUR</Currency>", "<Currency>EUR</Currency><Currency>USD</Currency>", "repeated <Currency>"),
    ("<Sku>CBL-2500</Sku>", "<Sku>CBL-2500</Sku><Discount>5</Discount>", "unexpected or repeated <Discount>"),
])
def test_xml_layout_is_enforced(tmp_path, customers, old, new, error):
    bad = XML.replace(old, new).replace("</Lines>", "</AuditHistory>", 1) if new == "<AuditHistory>" else XML.replace(old, new)
    out = run_files(tmp_path, customers, **{"good_xml": XML.replace("C-1099", "C-1001").replace("1450.00", "1405.00"),
                                            "bad_xml": bad})
    assert out["good.xml"].status == "accepted"
    assert rules(out["bad.xml"]) == ["parse_failed"] and error in out["bad.xml"].issues[0].message


def test_malformed_and_doctype_xml_are_rejected(tmp_path, customers):
    out = run_files(tmp_path, customers, **{"broken_xml": "<PurchaseOrder><Header>",
                                            "entity_xml": '<!DOCTYPE x [<!ENTITY a "aaaa">]><PurchaseOrder>&a;</PurchaseOrder>'})
    assert [rules(r) for r in out.values()] == [["parse_failed"]] * 2


# --- batch robustness (OE-04) and input types (OE-13) -----------------------------------------

def test_bad_orders_do_not_stop_the_batch(tmp_path, customers):
    def order(ref, cur="EUR", price="9,50", total="114,00"):
        return f"{ref};C-1003;03.12.2026;;{cur};PAL-1200;Pallet;12;{price};{total}"
    rows = [order("   "), order("B-2", cur="euro"), order("B-3", price="99999999999,00"), order("B-4", price="1e3"), order("B-5")]
    out = run_files(tmp_path, customers, **{"orders_csv": "\n".join([CSV_HEAD] + rows) + "\n", "z_txt": EMAIL})
    assert {k: r.status for k, r in out.items()} == {"orders.csv#?": "review", "orders.csv#B-2": "review",
                                                     "orders.csv#B-3": "review", "orders.csv#B-4": "review",
                                                     "orders.csv#B-5": "accepted", "z.txt": "accepted"}
    assert "required_field" in rules(out["orders.csv#?"]) and "currency_valid" in rules(out["orders.csv#B-2"])
    assert "price_valid" in rules(out["orders.csv#B-3"]) and "price_valid" in rules(out["orders.csv#B-4"])


def test_unrecognised_text_goes_to_review(customers):
    r = run_text("Hello, can you call me back about pricing?", customers)
    assert r.status == "review" and "required_field" in rules(r)


def test_only_supported_types_are_read(tmp_path):
    (tmp_path / "image.png").write_bytes(b"\x89PNG")
    (tmp_path / "mail.eml").write_text(EMAIL)
    assert load_documents(tmp_path) == []
    with pytest.raises(ValueError, match="unsupported file type"):
        load_documents(tmp_path / "mail.eml")
