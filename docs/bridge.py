"""Browser adapter: use the same path-based pipeline and JSON output as the CLI."""
import json
from pathlib import Path
from orderflow.pipeline import process_path, write_outputs
from orderflow.extractors import RuleExtractor


def run_demo(text, suffix):
    if suffix not in {"txt", "csv", "xml"}:
        raise ValueError("Choose text, CSV or XML")
    path = Path("/input." + suffix)
    path.write_text(text, encoding="utf-8")
    results = process_path(path, extractor=RuleExtractor())
    records, exceptions = write_outputs(results, Path("/result"))
    return json.dumps({"records": json.loads(records.read_text()),
                       "exceptions": json.loads(exceptions.read_text())})
