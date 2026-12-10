"""parse -> injection guard -> extract -> validate -> records.json / exceptions.json"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .extractors import Extractor, RuleExtractor
from .guard import scan_for_injection
from .models import ExtractedOrder, Issue, OrderRecord
from .parsers import Document, load_documents
from .validate import load_customers, validate


@dataclass
class Result:
    source: str
    kind: str
    extractor: str
    order: ExtractedOrder
    issues: list[Issue]
    record: OrderRecord | None

    @property
    def status(self) -> str:
        return "accepted" if self.record is not None and not self.issues else "review"


def process_document(doc: Document, extractor: Extractor, customers: dict[str, str]) -> Result:
    if doc.error:
        issue = Issue(rule="parse_failed", field="document", message=doc.error, snippet=doc.text[:240])
        return Result(doc.source, doc.kind, "none", ExtractedOrder(), [issue], None)
    flags = scan_for_injection(doc.text)  # decided by code, before any model sees the text
    if doc.structured is not None:
        order, used = doc.structured, "structured"
    else:
        try:
            order, used = extractor.extract(doc.text), extractor.name
        except Exception as exc:  # network, refusal, bad JSON: never crash the batch
            issue = Issue(rule="extraction_failed", field="document", message=f"{type(exc).__name__}: {exc}",
                          snippet=doc.text[:240])
            return Result(doc.source, doc.kind, extractor.name, ExtractedOrder(), flags + [issue], None)
    record, issues = validate(order, doc.text, customers, doc.source)
    issues = flags + issues
    return Result(doc.source, doc.kind, used, order, issues, None if issues else record)


def process_path(path: Path, extractor: Extractor | None = None, customers: dict[str, str] | None = None) -> list[Result]:
    extractor = extractor or RuleExtractor()
    customers = customers if customers is not None else load_customers()
    return [process_document(d, extractor, customers) for d in load_documents(Path(path))]


def write_outputs(results: list[Result], out_dir: Path) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    records = [r.record.model_dump(mode="json") for r in results if r.status == "accepted"]
    exceptions = [{"source": r.source, "kind": r.kind, "extractor": r.extractor, "order_id": r.order.order_id,
                   "issues": [i.model_dump() for i in r.issues], "extracted": r.order.model_dump()}
                  for r in results if r.status == "review"]
    rec_path, exc_path = out_dir / "records.json", out_dir / "exceptions.json"
    rec_path.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    exc_path.write_text(json.dumps(exceptions, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return rec_path, exc_path
