import json

import pytest

from orderflow.extractors import RuleExtractor
from orderflow.parsers import load_documents
from orderflow.pipeline import process_path, write_outputs

from .conftest import SAMPLES


@pytest.fixture(scope="module")
def results():
    return {r.source.split("/")[-1]: r for r in process_path(SAMPLES)}


def rules(result):
    return sorted({i.rule for i in result.issues})


def test_sample_folder_yields_five_orders(results):
    assert sorted(results) == ["edi_order.xml", "email_order.txt", "erp_export.csv#SO-24-1187",
                               "erp_export.csv#SO-24-1188", "pdf_extract_po.txt"]


def test_email_is_accepted_and_ignores_quoted_reply(results):
    r = results["email_order.txt"]
    assert r.kind == "email" and r.extractor == "rule" and r.status == "accepted"
    assert [(ln.sku, ln.quantity) for ln in r.record.lines] == [("NTR-1002", 2), ("TAP-0450", 10), ("KNF-0007", 1)]
    assert str(r.record.total) == "53.80" and r.record.order_date.isoformat() == "2026-11-30"


def test_csv_clean_order_is_accepted_with_decimal_commas(results):
    r = results["erp_export.csv#SO-24-1187"]
    assert r.status == "accepted" and str(r.record.total) == "1149.00" and r.record.customer_id == "C-1003"


def test_csv_bad_order_goes_to_review(results):
    r = results["erp_export.csv#SO-24-1188"]
    assert r.status == "review" and r.record is None
    assert rules(r) == ["delivery_after_order", "quantity_positive", "sku_format"]
    assert all("lbl-77" in i.snippet for i in r.issues)


def test_xml_unknown_customer_and_total_mismatch(results):
    r = results["edi_order.xml"]
    assert rules(r) == ["known_customer", "total_matches"]
    snippets = {i.rule: i.snippet for i in r.issues}
    assert snippets == {"known_customer": "<BuyerId>C-1099</BuyerId>", "total_matches": "<TotalAmount>1450.00</TotalAmount>"}


def test_pdf_text_is_extracted_but_held_for_injection(results):
    r = results["pdf_extract_po.txt"]
    assert r.kind == "pdf_text" and r.status == "review" and rules(r) == ["prompt_injection"]
    assert [ln.sku for ln in r.order.lines] == ["BLT-0816", "NUT-0008", "WSH-0008"]
    assert r.order.stated_total == "105.00" and r.order.delivery_date == "2026-12-15"


def test_outputs_split_records_and_exceptions(results, tmp_path):
    rec_path, exc_path = write_outputs(list(results.values()), tmp_path)
    records, exceptions = json.loads(rec_path.read_text()), json.loads(exc_path.read_text())
    assert sorted(r["order_id"] for r in records) == ["BW-55102", "SO-24-1187"]
    assert sorted(e["order_id"] for e in exceptions) == ["HH-2026-0412", "KL-88013", "SO-24-1188"]
    for e in exceptions:
        assert e["issues"] and all(i["rule"] and i["snippet"] for i in e["issues"])


def test_malformed_and_doctype_xml_are_rejected(tmp_path, customers):
    (tmp_path / "broken.xml").write_text("<PurchaseOrder><Header>")
    (tmp_path / "entity.xml").write_text('<!DOCTYPE x [<!ENTITY a "aaaa">]><PurchaseOrder>&a;</PurchaseOrder>')
    out = process_path(tmp_path, RuleExtractor(), customers)
    assert [(r.status, [i.rule for i in r.issues]) for r in out] == [("review", ["parse_failed"])] * 2


def test_unrecognised_text_goes_to_review(tmp_path, customers):
    (tmp_path / "note.txt").write_text("Hello, can you call me back about pricing?")
    (r,) = process_path(tmp_path, RuleExtractor(), customers)
    assert r.status == "review" and "required_field" in rules(r)


def test_loader_skips_unknown_file_types(tmp_path):
    (tmp_path / "image.png").write_bytes(b"\x89PNG")
    assert load_documents(tmp_path) == []
