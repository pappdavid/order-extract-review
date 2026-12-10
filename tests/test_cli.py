import json
import os
import subprocess
import sys

import pytest

from orderflow.__main__ import main

from .conftest import ROOT


def test_cli_prints_summary_table(tmp_path, capsys):
    assert main([str(ROOT / "samples"), "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    header, *rows = out.splitlines()[:6]
    assert header.split() == ["SOURCE", "ORDER", "CUSTOMER", "LINES", "TOTAL", "EXTRACTOR", "STATUS", "ISSUES"]
    assert any("email_order.txt" in r and "accepted" in r for r in rows)
    assert any("pdf_extract_po.txt" in r and "prompt_injection" in r for r in rows)
    assert "2 accepted" in out and "3 for review" in out
    assert len(json.loads((tmp_path / "records.json").read_text())) == 2


def test_python_dash_m_entry_point(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
    proc = subprocess.run([sys.executable, "-m", "orderflow", "samples/", "--out", str(tmp_path)],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "KL-88013" in proc.stdout and (tmp_path / "exceptions.json").exists()


def test_cli_llm_without_key_is_a_clear_error(capsys):
    with pytest.raises(SystemExit) as exc:
        main([str(ROOT / "samples"), "--extractor", "llm"])
    assert exc.value.code == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().err
