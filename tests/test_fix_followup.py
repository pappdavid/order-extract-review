"""Regressions for the independently verified fix follow-up."""

import json

import pytest

from orderflow.__main__ import main
from orderflow.validate import load_customers

from .conftest import SAMPLES
from .test_review_round2 import CSV, EMAIL, PDF_CLEAN, llm, rule_output, run


@pytest.mark.parametrize("body", [
    'customer_id,name\nC-1001,"Brightwater\nC-1002,Halvorsen\n',
    'customer_id,name\nC-1001,"Brightwater"junk\n',
])
def test_malformed_master_quoting_is_rejected(tmp_path, body):
    master = tmp_path / "customers.csv"
    master.write_text(body)
    with pytest.raises(ValueError, match="cannot read master data"):
        load_customers(master)


def test_cli_rejects_malformed_master_before_writing_records(tmp_path, capsys):
    master = tmp_path / "customers.csv"
    master.write_text('customer_id,name\nC-1001,"Brightwater\nC-1002,Halvorsen\n')
    output = tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        main([str(SAMPLES / "email_order.txt"), "--customers", str(master), "--out", str(output)])
    assert exc.value.code == 2
    assert "cannot read master data" in capsys.readouterr().err
    assert not output.exists()


def test_valid_multiline_master_name_is_preserved(tmp_path):
    master = tmp_path / "customers.csv"
    master.write_text('customer_id,name\nC-1001,"Brightwater\nLogistics"\nC-1002,Halvorsen\n')
    assert load_customers(master) == {"C-1001": "Brightwater\nLogistics", "C-1002": "Halvorsen"}


@pytest.mark.parametrize("label", ["Customer notes", "Customer notice", "Customer numberplate", "Customer identity"])
@pytest.mark.parametrize("model", [False, True])
def test_customer_prose_is_not_an_id_header(label, model):
    text = EMAIL + f"\n{label}: Please use the loading dock.\n"
    result = run(text, llm(rule_output(EMAIL)) if model else None)
    assert result.status == "accepted"
    assert result.record.customer_id == "C-1001"


@pytest.mark.parametrize("label", ["Customer no", "Customer no.", "Customer number", "Customer ID", "Customer #"])
def test_supported_customer_labels_still_extract(label):
    result = run(EMAIL.replace("Customer no:", f"{label}:"))
    assert result.status == "accepted"
    assert result.record.customer_id == "C-1001"


@pytest.mark.parametrize("suffix", ["BOX", "DIN", "ISO", "SET", "RED", "EUR"])
@pytest.mark.parametrize("model", [False, True])
def test_uppercase_description_suffix_is_not_quantity_currency(suffix, model):
    text = PDF_CLEAN.replace("Hex bolt M8x16, zinc", f"Hex bolt {suffix}")
    result = run(text, llm(rule_output(text)) if model else None, kind="pdf_text")
    assert result.status == "accepted"
    assert result.record.lines[0].description == f"Hex bolt {suffix}"
    assert result.record.lines[0].quantity == 500


@pytest.mark.parametrize("suffix", ["BOX", "EUR"])
def test_description_suffix_does_not_hide_wrong_printed_amount(suffix):
    text = PDF_CLEAN.replace("Hex bolt M8x16, zinc", f"Hex bolt {suffix}").replace("60.00", "70.00")
    out = rule_output(text)
    out["lines"][0].update(description="70.00", line_amount=None)
    result = run(text, llm(out), kind="pdf_text")
    assert result.status == "review"
    assert any(i.rule in {"unsupported_by_source", "unmapped_source_value"} for i in result.issues)


@pytest.mark.parametrize("reference", ["PO/2026/001", "PO/2026/#001", "PO-001"])
def test_cli_source_retains_filename_with_slashes_in_reference(tmp_path, capsys, reference):
    source = tmp_path / "nested#directory" / "slash#orders.csv"
    source.parent.mkdir()
    source.write_text("\n".join(CSV.replace("SO-24-1187", reference).splitlines()[:3]) + "\n")
    output = tmp_path / "out"
    assert main([str(source), "--out", str(output)]) == 0
    row = capsys.readouterr().out.splitlines()[1]
    assert row.startswith(f"slash#orders.csv#{reference}  ")
    records = json.loads((output / "records.json").read_text())
    assert len(records) == 1
    assert records[0]["source"] == f"{source}#{reference}"
