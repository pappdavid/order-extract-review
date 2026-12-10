"""Regressions for the independently verified December audit findings."""

import subprocess
import sys
from pathlib import Path

import pytest

from orderflow.__main__ import main
from orderflow.validate import load_customers
from .conftest import SAMPLES
from .test_review_round2 import EMAIL, PDF_CLEAN, llm, rule_output, run

ROOT = Path(__file__).resolve().parents[1]


def test_whitespace_heavy_item_finishes_within_timeout():
    script = "from orderflow.extractors import RuleExtractor; RuleExtractor().extract('1 x ABC-1234 ' + ' ' * 20000)"
    subprocess.run([sys.executable, "-c", script], check=True, timeout=3)


@pytest.mark.parametrize("field, old, new, expected", [
    ("customer_id", "Customer no: C-1001", "Customer no: C-1001 C-1002", "review"),
    ("currency", "PO: BW-55102", "PO: BW-55102\nCurrency: EUR USD", "review"),
    ("order_id", "PO: BW-55102", "PO: BW-55102 REV 2", "accepted"),
])
def test_full_header_suffix_is_preserved(field, old, new, expected):
    result = run(EMAIL.replace(old, new))
    assert result.status == expected
    assert getattr(result.order, field) == new.splitlines()[-1].split(": ", 1)[1]


@pytest.mark.parametrize("old, new", [
    ("Customer no: C-1001", "Customer no: C-1001 C-1002"),
    ("PO: BW-55102", "PO: BW-55102 REV 2"),
    ("PO: BW-55102", "PO: BW-55102\nCurrency: EUR USD"),
])
def test_model_cannot_truncate_labelled_header(old, new):
    result = run(EMAIL.replace(old, new), llm(rule_output(EMAIL)))
    assert result.status == "review"
    assert any(i.rule == "header_value_mismatch" for i in result.issues)


@pytest.mark.parametrize("qty", ["1", "0"])
@pytest.mark.parametrize("model", [False, True])
def test_unconsumed_free_or_invalid_item_requires_review(qty, model):
    text = EMAIL.replace("Total: 53.80 EUR", f"{qty} x ABC-1234 Complimentary gloves 0.00 EUR\nTotal: 53.80 EUR")
    result = run(text, llm(rule_output(EMAIL)) if model else None)
    assert result.status == "review"
    assert any(i.rule == "unmapped_source_line" and "ABC-1234" in i.snippet for i in result.issues)


@pytest.mark.parametrize("date", ["07.12.2026", "01.01.2020", "not-a-date"])
def test_present_delivery_date_cannot_be_omitted(date):
    text = EMAIL.replace("07.12.2026", date)
    result = run(text, llm(rule_output(text, delivery_date=None)))
    assert result.status == "review"
    assert any(i.rule == "header_value_mismatch" and i.field == "delivery_date" for i in result.issues)


def test_absent_delivery_date_remains_optional():
    text = EMAIL.replace("Deliver by: 07.12.2026\n", "")
    assert run(text, llm(rule_output(text))).status == "accepted"


@pytest.mark.parametrize("header, row", [
    ("customer_id,name,name", "C-1001,Original,WRONG COMPANY"),
    ("customer_id,customer_id,name", "C-1002,C-1001,Wrong buyer"),
])
def test_duplicate_master_headers_rejected_by_loader_and_cli(tmp_path, capsys, header, row):
    master = tmp_path / "customers.csv"
    master.write_text(f"{header}\n{row}\n")
    with pytest.raises(ValueError, match="duplicate column"):
        load_customers(master)
    with pytest.raises(SystemExit) as exc:
        main([str(SAMPLES / "email_order.txt"), "--customers", str(master), "--out", str(tmp_path / "out")])
    assert exc.value.code == 2
    assert "duplicate column" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_unique_extra_master_columns_remain_supported(tmp_path):
    master = tmp_path / "customers.csv"
    master.write_text("customer_id,name,note\nC-1001,Original,Extra\n")
    assert load_customers(master) == {"C-1001": "Original"}


def test_printed_amount_cannot_be_consumed_as_description():
    text = PDF_CLEAN.replace("25.00", "35.00")
    out = rule_output(text)
    out["lines"][1].update(description="35.00", line_amount=None)
    result = run(text, llm(out), kind="pdf_text")
    assert result.status == "review"
    assert any(i.rule == "unmapped_source_value" and "35.00" in i.snippet for i in result.issues)


def test_numeric_description_is_still_supported():
    text = PDF_CLEAN.replace("Hex nut M8, zinc", "Hex nut 35.00 zinc")
    assert run(text, llm(rule_output(text)), kind="pdf_text").status == "accepted"


@pytest.mark.parametrize("metadata", ["Total items: 3", "Total weight: 5 kg"])
def test_total_metadata_is_not_monetary_total(metadata):
    result = run(EMAIL.replace("Total: 53.80 EUR", f"{metadata}\nTotal: 53.80 EUR"))
    assert result.status == "accepted"
    assert result.order.stated_total == "53.80 EUR"


def test_repository_link_preserves_current_tab():
    from html.parser import HTMLParser

    class Links(HTMLParser):
        links = []

        def handle_starttag(self, tag, attrs):
            if tag == "a":
                self.links.append(dict(attrs))

    parser = Links()
    parser.feed((ROOT / "docs/index.html").read_text())
    link = next(link for link in parser.links if link.get("href") == "https://github.com/pappdavid/order-extract-review")
    assert link.get("target") == "_blank"
    assert {"noopener", "noreferrer"} <= set(link.get("rel", "").split())


def test_readme_has_no_missing_original_spec_reference():
    assert "TASK.md" not in (ROOT / "README.md").read_text()


def test_distribution_status_does_not_claim_existing_application_citations():
    readme = (ROOT / "README.md").read_text()
    assert "CV and application references are managed separately from this repository." in readme


def test_oversized_source_line_requires_review():
    result = run(EMAIL + "\n" + "X" * 4097)
    assert result.status == "review"
    assert any(i.rule == "source_line_too_long" for i in result.issues)


def test_compact_quantity_on_unconsumed_item_requires_review():
    result = run(EMAIL + "\n1x ABC-1234 Complimentary gloves 0.00 EUR")
    assert result.status == "review"
    assert any(i.rule == "unmapped_source_line" for i in result.issues)


def test_pdf_reference_revision_preserved_before_page_metadata():
    text = PDF_CLEAN.replace("HH-2026-0412", "HH-2026-0412 REV 2")
    result = run(text, kind="pdf_text")
    assert result.status == "accepted"
    assert result.record.order_id == "HH-2026-0412 REV 2"


def test_demo_contains_current_package_sources():
    for source in (ROOT / "orderflow").rglob("*"):
        if source.is_file() and source.suffix in {".py", ".csv"}:
            assert (ROOT / "docs/py/orderflow" / source.relative_to(ROOT / "orderflow")).read_bytes() == source.read_bytes()
