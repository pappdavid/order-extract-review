"""CLI: python -m orderflow samples/ [--out out] [--extractor rule|llm]"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .extractors import get_extractor
from .pipeline import Result, process_path, write_outputs
from .validate import DEFAULT_CUSTOMERS, load_customers

COLUMNS = ("SOURCE", "ORDER", "CUSTOMER", "LINES", "STATED TOTAL", "CUR", "EXTRACTOR", "STATUS", "ISSUES")


def format_table(results: list[Result]) -> str:
    rows = [COLUMNS]
    for r in results:
        rules = sorted({i.rule for i in r.issues})
        reference = f"#{r.order.order_id or '?'}" if r.kind == "csv" and r.extractor == "structured" else ""
        filename = Path(r.source.removesuffix(reference)).name + reference
        rows.append((filename, r.order.order_id or "-", r.order.customer_id or "-", str(len(r.order.lines)),
                     " ".join((r.order.stated_total or "-").split()), r.order.currency or "-", r.extractor, r.status, ", ".join(rules) or "-"))
    widths = [max(len(row[i]) for row in rows) for i in range(len(COLUMNS))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="orderflow", description=__doc__)
    ap.add_argument("path", type=Path, help="a document or a folder of documents")
    ap.add_argument("--out", type=Path, default=Path("out"), help="where records.json and exceptions.json go")
    ap.add_argument("--extractor", choices=("rule", "llm"), default="rule",
                    help="rule (offline, default) or llm (sends free-text documents to OPENAI_BASE_URL)")
    ap.add_argument("--customers", type=Path, default=DEFAULT_CUSTOMERS, help="customer master data CSV")
    args = ap.parse_args(argv)
    if not args.path.exists():
        ap.error(f"{args.path} does not exist")
    try:
        extractor = get_extractor(args.extractor)
    except ValueError as exc:
        ap.error(str(exc))
    try:
        results = process_path(args.path, extractor, load_customers(args.customers))
    except ValueError as exc:
        ap.error(str(exc))
    rec_path, exc_path = write_outputs(results, args.out)
    accepted = sum(r.status == "accepted" for r in results)
    print(format_table(results))
    print(f"\n{accepted} accepted -> {rec_path}   {len(results) - accepted} for review -> {exc_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
