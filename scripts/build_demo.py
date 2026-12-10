"""Refresh the static demo's unmodified Python package and synthetic samples."""
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
package = DOCS / "py" / "orderflow"
if package.exists():
    shutil.rmtree(package)
package.mkdir(parents=True)
for source in sorted((ROOT / "orderflow").rglob("*")):
    if source.is_file() and source.suffix in {".py", ".csv"}:
        target = package / source.relative_to(ROOT / "orderflow")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
samples = [
    ("email_order.txt", "Email · clean order", "txt"),
    ("erp_export.csv", "CSV · two orders, one held", "csv"),
    ("edi_order.xml", "XML · customer & total issues", "xml"),
    ("pdf_extract_po.txt", "PDF text · injection attempt", "txt"),
]
bundle = {
    "files": [p.relative_to(DOCS).as_posix() for p in sorted(package.rglob("*")) if p.is_file()],
    "samples": [{"name": name, "label": label, "format": fmt,
                 "text": (ROOT / "samples" / name).read_text(encoding="utf-8")}
                for name, label, fmt in samples],
}
(DOCS / "bundle.json").write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
(DOCS / ".nojekyll").touch()
assert len(bundle["files"]) == len(list((ROOT / "orderflow").glob("*.py"))) + 1
assert len(bundle["samples"]) == 4
print(f"Built {len(bundle['files'])} package files and {len(samples)} samples in docs/")
