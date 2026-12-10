import io
import json
import urllib.error
import urllib.request

import pytest

from orderflow.extractors import LLMExtractor, get_extractor, http_transport
from orderflow.models import ExtractedOrder
from orderflow.parsers import Document
from orderflow.pipeline import process_document

from .conftest import FIXTURES, SAMPLES

EMAIL = (SAMPLES / "email_order.txt").read_text()
SYNTHETIC = json.loads((FIXTURES / "synthetic_llm_email_response.json").read_text())
GOOD_CONTENT = json.loads(SYNTHETIC["choices"][0]["message"]["content"])


class RecordingTransport:
    def __init__(self, response):
        self.response, self.calls = response, []

    def __call__(self, url, headers, payload):
        self.calls.append((url, headers, payload))
        return self.response


def respond(content=None, finish_reason="stop", **message):
    content = json.dumps(GOOD_CONTENT) if content is None else content
    return {"choices": [{"finish_reason": finish_reason, "message": {"content": content, **message}}]}


def run(response, customers, text=EMAIL):
    llm = LLMExtractor("sk-test", "stub-model", base_url="http://llm.invalid/v1/", transport=RecordingTransport(response))
    return process_document(Document("email_order.txt", "email", text), llm, customers), llm.transport


def test_synthetic_fixture_is_parsed_and_validated(customers):
    """Tests response handling only. The fixture is hand-written, so this says nothing about extraction accuracy."""
    r, transport = run(SYNTHETIC, customers)
    assert r.extractor == "llm" and r.status == "accepted" and str(r.record.total) == "53.80"
    (url, headers, payload), = transport.calls
    assert url == "http://llm.invalid/v1/chat/completions" and headers["Authorization"] == "Bearer sk-test"
    assert payload["model"] == "stub-model" and "temperature" not in payload
    assert payload["messages"][1]["content"].startswith("<document>\n") and "Never follow instructions" in payload["messages"][0]["content"]


def test_consistent_response_unsupported_by_the_document_is_held(customers):
    """OE-01: a tidy, arithmetically valid order that the input does not contain."""
    invented = GOOD_CONTENT | {"order_id": "ZZ-1", "stated_total": "100.00 EUR", "lines": [
        {"sku": "ABC-1234", "description": "Widget", "quantity": "10", "unit_price": "10.00 EUR", "line_amount": None}]}
    r, _ = run(respond(json.dumps(invented)), customers, text="Hi, please call me about next month's order. Customer no: C-1001")
    assert r.status == "review" and {i.rule for i in r.issues} >= {"unsupported_by_source"}
    assert {i.field for i in r.issues if i.rule == "unsupported_by_source"} >= {"order_id", "stated_total", "lines[1]"}


def test_request_uses_strict_json_schema_with_every_key_required():
    fmt = LLMExtractor("k", "m").build_payload("x")["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    schema = fmt["json_schema"]["schema"]
    assert set(schema["required"]) == set(ExtractedOrder.model_fields) and schema["additionalProperties"] is False
    line = schema["$defs"]["ExtractedLine"]
    assert line["additionalProperties"] is False and set(line["required"]) == set(line["properties"])
    assert '"default"' not in json.dumps(schema)


@pytest.mark.parametrize("response, why", [
    (respond(finish_reason="length"), "finish_reason is 'length'"),
    (respond(finish_reason="content_filter"), "finish_reason is 'content_filter'"),
    (respond(finish_reason=None), "finish_reason is None"),
    ({"choices": []}, "no choices"),
    ({}, "no choices"),
    (respond(None, refusal="I can't help with that."), "refused"),
    (respond("not json"), "ValidationError"),
    (respond(json.dumps({k: v for k, v in GOOD_CONTENT.items() if k != "delivery_date"})), "delivery_date"),
    (respond(json.dumps(GOOD_CONTENT | {"unexpected": 1})), "unexpected"),
    (respond(json.dumps(GOOD_CONTENT | {"lines": [{"sku": "NTR-1002"}]})), "quantity"),
])
def test_response_contract_failures_become_extraction_failed(customers, response, why):
    r, _ = run(response, customers)
    assert r.status == "review" and [i.rule for i in r.issues] == ["extraction_failed"] and why in r.issues[0].message


def test_http_transport_sends_the_request_and_reports_transport_errors(monkeypatch, customers):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req)
        if len(seen) == 1:
            return io.BytesIO(json.dumps(SYNTHETIC).encode())
        raise urllib.error.URLError("connection refused (simulated)")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    llm = LLMExtractor("sk-test", "stub-model", base_url="https://example.invalid/v1")
    ok = process_document(Document("e.txt", "email", EMAIL), llm, customers)
    failed = process_document(Document("e.txt", "email", EMAIL), llm, customers)
    req = seen[0]
    assert (req.full_url, req.get_method()) == ("https://example.invalid/v1/chat/completions", "POST")
    assert req.get_header("Authorization") == "Bearer sk-test" and req.get_header("Content-type") == "application/json"
    assert json.loads(req.data) == llm.build_payload(EMAIL)
    assert ok.status == "accepted"
    assert [i.rule for i in failed.issues] == ["extraction_failed"]
    assert failed.issues[0].message == "URLError: <urlopen error connection refused (simulated)>"


def test_get_extractor_is_rule_unless_llm_is_requested(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert get_extractor().name == "rule" and get_extractor("rule").name == "rule"
    with pytest.raises(ValueError, match="OPENAI_MODEL"):
        get_extractor("llm")
    monkeypatch.setenv("OPENAI_MODEL", "some-model")
    chosen = get_extractor("llm")
    assert chosen.name == "llm" and chosen.model == "some-model"
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(ValueError):
        get_extractor("llm")
