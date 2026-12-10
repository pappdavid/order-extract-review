"""parse -> injection guard -> extract -> validate -> records.json / exceptions.json"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .extractors import Extractor, RuleExtractor, header_conflicts
from .evidence import locate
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
        issue = Issue(rule="parse_failed", field="document", message=doc.error,
                      snippet=doc.error_at or "(no single source line for this error)")
        return Result(doc.source, doc.kind, "none", ExtractedOrder.empty(), [issue], None)
    flags = scan_for_injection(doc.lines())  # decided by code, before any model sees the text
    if doc.structured is not None:
        order, used, refs, issues = doc.structured, "structured", doc.refs, list(doc.issues)
    else:
        skipped = bool(flags) and not isinstance(extractor, RuleExtractor)
        if skipped:
            extractor = RuleExtractor()  # flagged text is never sent to a remote model
        used = extractor.name + (" (llm skipped)" if skipped else "")
        try:
            order = extractor.extract(doc.text)
        except Exception as exc:  # network, refusal, bad or truncated JSON: never crash the batch
            issue = Issue(rule="extraction_failed", field="document", message=f"{type(exc).__name__}: {exc}",
                          snippet=doc.text[:240])
            return Result(doc.source, doc.kind, extractor.name, ExtractedOrder.empty(), flags + [issue], None)
        refs, issues = locate(order, doc.lines())
        issues = header_conflicts(doc.lines()) + issues
    try:
        record, rule_issues = validate(order, refs, customers, doc.source)
    except Exception as exc:  # defensive: a bad document must not abort the batch
        record, rule_issues = None, [Issue(rule="validation_error", field="document", message=f"{type(exc).__name__}: {exc}",
                                           snippet=doc.text[:240])]
    issues = flags + issues + rule_issues
    return Result(doc.source, doc.kind, used, order, issues, None if issues else record)


def process_path(path: Path, extractor: Extractor | None = None, customers: dict[str, str] | None = None) -> list[Result]:
    extractor = extractor or RuleExtractor()
    customers = customers if customers is not None else load_customers()
    return [_isolated(d, extractor, customers) for d in load_documents(Path(path))]


def _isolated(doc: Document, extractor: Extractor, customers: dict[str, str]) -> Result:
    """Last-resort per-document isolation: an unexpected error becomes a review item, not a failed batch."""
    try:
        return process_document(doc, extractor, customers)
    except Exception as exc:
        issue = Issue(rule="internal_error", field="document", message=f"{type(exc).__name__}: {exc}", snippet="(not located)")
        return Result(doc.source, doc.kind, "none", ExtractedOrder.empty(), [issue], None)


def write_outputs(results: list[Result], out_dir: Path) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    records = [r.record.model_dump(mode="json") for r in results if r.record is not None and not r.issues]
    exceptions = [{"source": r.source, "kind": r.kind, "extractor": r.extractor, "order_id": r.order.order_id,
                   "issues": [i.model_dump() for i in r.issues], "extracted": r.order.model_dump()}
                  for r in results if r.status == "review"]
    rec_path, exc_path = out_dir / "records.json", out_dir / "exceptions.json"
    rec_path.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    exc_path.write_text(json.dumps(exceptions, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return rec_path, exc_path
