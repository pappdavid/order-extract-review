# order-extract-review

Live demo: https://pappdavid.github.io/order-extract-review/

Portfolio/profile listings and application citations are pending and maintained outside this repository. This repository does not establish that any current CV or application cites the project.

Personal demo, built Dec 2026. Not a product. No real customers, orders or companies are involved: every sample document and master-data row is fictional.

A small Python 3.12 pipeline that turns messy incoming order documents (an email, an ERP CSV export, an XML order, text extracted from a PDF) into validated JSON records for an ERP import. Anything that fails a rule goes to a human review queue instead, with the failing rule and the located source text: a CSV line number, an XML element path, or a line number in the text document.

```
file -> parse -> injection guard -> extract -> source evidence -> validate -> records.json     (accepted)
                                                                           -> exceptions.json  (review queue)
```

## Browser demo

Pick a synthetic email, CSV, XML or PDF-text sample, edit it or paste your own input, and run the real rule pipeline in the browser. The demo displays accepted record JSON and review issues with source snippets. No LLM, API key, backend or input upload. The rule extractor supports the layouts shown in the samples; PDF input is already-extracted text, not an uploaded PDF.

![Live browser demo showing accepted records and review issues](docs/screenshot.png)

### Rebuild the demo

```bash
python3 scripts/build_demo.py
python3 -m http.server 8793 --directory docs
# Open http://localhost:8793
```

The build script copies the unmodified `orderflow` Python files and customer CSV into `docs/py/`, and embeds the four samples in `docs/bundle.json`. Rebuild after changing the package or samples and commit the generated files. All site assets use relative paths. The only external runtime dependency is Pyodide **0.27.7**, loaded from `https://cdn.jsdelivr.net/pyodide/v0.27.7/full/`, with its bundled Pydantic **2.10.5**. Internet is required for the initial download; after the ready indicator appears, all samples and Python code are in memory and reruns work offline in that tab. A fresh load still needs internet. Inputs and results are held in browser memory and are lost on reload.

To repeat the browser checks with Playwright available, serve `docs/` as above and run `node scripts/check_demo.cjs` (requires the `playwright` Node package and its Chromium browser). This checks all samples, edited input, audit regressions on desktop and mobile, repository navigation, malformed XML, offline reruns, mobile width and console errors, and refreshes the screenshots.

For GitHub Pages, select **Deploy from a branch → default branch → /docs** in the repository's Pages settings. No build service is required; `docs/.nojekyll` preserves the Python package files. Publishing and repository settings are managed separately from this local commit.

## Run it

```bash
pip install -e ".[dev]"                          # only runtime dependency: pydantic
python -m orderflow samples/ --extractor rule    # offline; writes out/records.json and out/exceptions.json
pytest -q
```

`--extractor rule` is also the default. Nothing leaves the machine unless you pass `--extractor llm`; an `OPENAI_API_KEY` in your environment is not enough on its own.

Output on the bundled samples:

```
SOURCE                     ORDER         CUSTOMER  LINES  STATED TOTAL  CUR  EXTRACTOR   STATUS    ISSUES
edi_order.xml              KL-88013      C-1099    2      1450.00       EUR  structured  review    known_customer, total_matches
email_order.txt            BW-55102      C-1001    3      53.80 EUR     EUR  rule        accepted  -
erp_export.csv#SO-24-1187  SO-24-1187    C-1003    2      1.149,00      EUR  structured  accepted  -
erp_export.csv#SO-24-1188  SO-24-1188    C-1001    2      51,60         EUR  structured  review    delivery_after_order, quantity_positive, sku_format
pdf_extract_po.txt         HH-2026-0412  C-1002    3      EUR 105.00    EUR  rule        review    prompt_injection

2 accepted -> out/records.json   3 for review -> out/exceptions.json
```

Options: `--out DIR`, `--extractor rule|llm`, `--customers PATH` for another master-data CSV (columns `customer_id` and `name`, both non-blank, ids unique, column names unique, valid CSV quoting; malformed data stops the run with a clear error). Properly quoted multiline names and additional unique columns are supported.

## The samples

| File | What it is | Expected outcome |
|---|---|---|
| `samples/email_order.txt` | Free-text email with a quoted earlier order underneath | Accepted. The quoted reply is ignored. |
| `samples/erp_export.csv` | Semicolon CSV with decimal commas, two orders | One accepted; one held for a bad SKU, quantity 0 and a delivery date before the order date |
| `samples/edi_order.xml` | EDI-style XML | Held: unknown customer, stated total does not match the lines |
| `samples/pdf_extract_po.txt` | Plain text standing in for text pulled out of a PDF | Fields extract cleanly, but held because the document contains a hidden "note to the AI" asking to skip review |

## How it works

**Parse** (`orderflow/parsers.py`). Only `.txt`, `.csv` and `.xml` are read; anything else is skipped in a folder and rejected when passed directly. There is no MIME decoding, so `.eml` files are not supported. Files must be valid UTF-8. A file that cannot be read or decoded becomes a `parse_failed` review item, with no bytes silently replaced, and the rest of the batch is still processed. Line numbers everywhere (snippets, guard flags, parse errors) count physical lines split on `\n`, the same way the `csv` module does. CSV and XML are mapped to fields directly, and each supports exactly one layout:

- CSV: the header must contain exactly the expected columns, and every record except a physically empty line must have the same number of cells (a row of only `;` fails). Quoted fields are handled by the `csv` module. Empty files, header-only files and malformed rows become a `parse_failed` review item whose snippet is the failing row; other files in the batch are still processed. Rows are grouped by `order_ref`, and if rows of one order disagree on customer, dates, currency or total, a `header_conflict` issue lists both rows. Snippets are the raw source rows with their line numbers.
- XML: the root must be `<PurchaseOrder>` with exactly one `<Header>` and one `<Lines>`. `<Line>` elements are only accepted directly under `<Lines>`, and unknown or repeated tags are rejected. Field elements must hold plain text only; attributes anywhere, nested elements in a field, and text mixed with child elements are rejected. `DOCTYPE` is refused. Snippets are the element path plus the element itself; a malformed-XML error points at its source line.

Text files are classified as email or PDF text and passed on as raw text.

**Extract** (`orderflow/extractors.py`). Only free text goes through the pluggable extraction model:

- `RuleExtractor` (default): regular expressions for the email and PDF-table layouts in the samples. Deterministic and offline. Labelled header fields (`PO:`, `Customer no:`, `Currency:` and so on) are read one line at a time as complete values, so `C-1001-EXT` stays `C-1001-EXT`. Amounts are captured as complete tokens (sign, trailing text and currency code included) so validation sees exactly what was written. In the supported PDF layout, a separately spaced `Page N of N` suffix is page metadata rather than part of the order reference. The order currency comes from an explicit `Currency:` field or the code on the stated total, never from the first currency code that happens to appear in the text.
- `LLMExtractor` (opt-in): calls the OpenAI Chat Completions API with `response_format` `json_schema` and `strict: true`. The schema is generated from the same pydantic model the rest of the pipeline uses. Every key is required; every scalar may be `null`, and `lines` is a non-null array (the prompt asks for `[]` when there are no order lines). Instructions are sent as a `developer` message, the role OpenAI documents for o1 and newer models; a model that only accepts `system` would need that one-word change. No `temperature` or other optional sampling parameters are sent. No specific model has been run against this request. Requires `OPENAI_API_KEY` and `OPENAI_MODEL` (no default model). `OPENAI_BASE_URL` can point at another server, but only one that implements this same structured-output contract will work; no other provider has been tested. A response is rejected (`extraction_failed`) unless `finish_reason` is `stop` and the content contains every key in the schema, with no extras.
- A document flagged by the injection guard is never sent to the remote model; the offline extractor fills in its review item instead (shown as `rule (llm skipped)`).
- For every free-text document, whichever extractor is used, a labelled header field that appears more than once with different values (two `Currency:` lines, say) is a `header_conflict`.

**Source evidence** (`orderflow/evidence.py`). For free text, every extracted value must appear in the document as a whole token. Quantities and amounts must equal a complete amount token in the source, sign and currency code included, so `53.80 EUR` is not evidence for a source `-53.80 EUR` and `8.90` is not evidence for `8.90 USD`. Each line item must match its own source line that contains its SKU, description, quantity, unit price and printed amount together. Quoted email lines do not count. Anything without evidence is an `unsupported_by_source` issue. The supported table layout is also parsed independently to require quantity, unit price and printed amount in their numeric fields; a description cannot consume a printed amount. If the matched source line has a number that no extracted field accounts for, such as a printed line amount the extractor returned as `null`, that is an `unmapped_source_value` issue. This is what stops an extractor, especially a model, from producing a tidy, arithmetically consistent order that the document does not contain. It is also where the line numbers in free-text snippets come from. Header-field snippets point at the first line containing the value and list any other lines that also contain it.

**Validate** (`orderflow/validate.py`). All rules run on every order and all failures found are reported, not just the first. The one dependency: the arithmetic comparisons (`line_amount_matches` against quantity x price, and `total_matches`) are skipped when a quantity or price they need is invalid, because that operand is already reported. A printed line amount is still parsed and currency-checked on its own.

| Rule | Checks |
|---|---|
| `required_field` | order id, customer id, order date, currency, stated total, at least one line, SKU on each line (blank counts as missing) |
| `sku_format` | SKU is exactly `AAA-0000` (ASCII letters and digits; same pattern as the output model) |
| `quantity_positive` | quantity is a whole number from 1 to 1,000,000, with no currency code |
| `price_valid` | unit price is a readable, non-negative amount |
| `line_amount_matches` | a printed line amount, where the document has one (PDF table), equals quantity x unit price after rounding |
| `total_matches` | stated total equals the sum of the rounded line totals exactly |
| `currency_valid` | currency is a 3-letter uppercase code, and every currency code written next to an amount matches it |
| `known_customer` | customer id exists in the master data (`orderflow/data/customers.csv` or `--customers`) |
| `date_valid` | order and delivery dates are readable (ISO, `dd.mm.yyyy`, `dd/mm/yyyy`, `Mon dd, yyyy`, `dd Mon yyyy`) |
| `delivery_after_order` | delivery date is not before the order date |

Amount syntax: a number with an optional sign and an optional 3-letter currency code before or after it. `1.149,00`, `1,149.00`, `9,50` and `-53.80 EUR` are accepted. Trailing text (`8.90abc`), exponents (`1e3`), inconsistent grouping, values above 1e9 and more than 6 decimal places are rejected. The precision limit keeps every quantity x price product exact within Python's 28-digit `Decimal` context, so rounding happens exactly once. One separator followed by exactly three digits (`1,234`, `1.234`) is ambiguous and also rejected, except after a leading zero (`0,125`).

Rounding: each line total is quantity x unit price rounded half-up to the cent, and the stated total must equal the sum of those rounded line totals with no tolerance. The record's `total` is that sum, which by then equals the stated total.

The pipeline adds `prompt_injection`, `unsupported_by_source`, `unmapped_source_value`, `unmapped_source_line`, `header_value_mismatch`, `source_line_too_long`, `header_conflict`, `parse_failed` and `extraction_failed`. Defensive `validation_error`, `record_invalid` and `internal_error` items cover anything unexpected, so one bad file or order cannot abort the batch. Bad master data (`--customers`) does stop the run, on purpose. Only an order with zero issues becomes an `OrderRecord` in `records.json`. Each entry in `exceptions.json` holds the source, the extractor used, the extracted fields and a list of `{rule, field, message, snippet}`. When no source location exists, for example for a missing value, the snippet says so explicitly instead of guessing.

**Prompt-injection guard** (`orderflow/guard.py`). Before extraction, every line is checked (after Unicode normalisation and removal of zero-width characters) against a short list of patterns such as "ignore previous instructions", "note to the AI", "skip the review" and "mark as approved". A hit adds a `prompt_injection` issue with the line number, and the order goes to review without reaching a remote model. The guard is a tripwire, not the protection itself. The protection is structural: document text never changes control flow, the model has no tools, the accept/review decision is made by code, and model output has to pass both the source-evidence check and the validation rules. One test uses a paraphrased instruction the guard misses, with a model that "obeys" it by rewriting quantities and total consistently; the order is held by the evidence check.

## What is real and what is stubbed

- **Real:** parsing, the rule-based extractor, source evidence, all validation rules, the injection guard, the output files and the CLI. These are what the test suite exercises.
- **Implemented but never run against a live API:** the LLM extractor. I did not call a real model while building this demo. Tests use a synthetic, hand-written fixture in the shape of a chat-completions response (`tests/fixtures/synthetic_llm_email_response.json`), plus stub transports and a stubbed `urlopen`. They check the outgoing request and the handling of truncated, filtered, refused, incomplete or invented responses and transport errors. They say nothing about how accurately any real model extracts these documents.
- **Stand-ins:** the "PDF" is a `.txt` file of already-extracted text; there is no PDF or OCR step. The master data is a three-row CSV. The CLI review queue is a JSON file; the browser demo displays those same issues in a UI.
- Tests block socket connections and clear `OPENAI_API_KEY`, `OPENAI_MODEL` and `OPENAI_BASE_URL`, so they run offline regardless of your environment.

## Limitations

- The rule-based extractor is tuned to the layouts in `samples/`. Unconsumed lines beginning with a quantity and `x`/`pcs`, or a supported SKU-like token, cause `unmapped_source_line` review, including items without `@ price`. Other unrecognised layouts may still be missed. Source lines over 4,096 characters after trimming go to review before extraction/evidence matching.
- Recognized labelled headers must be returned in full under the matching field, including optional delivery dates when present. Header values under unsupported labels are checked only for presence in the document; their meaning is not established.
- `header_conflict` in free text only sees header labels the rule patterns recognise. A value repeated under a label they do not know (`Buyer:` instead of `Customer no:`) is not compared.
- `unmapped_source_value` only looks at numbers on the matched line. A printed amount on the line below its item is not noticed.
- Header-field snippets in free text are the first line containing the value. When the value appears on more than one line, the snippet lists the other line numbers rather than claiming which one was used.
- The CSV and XML mappings each cover one fixed layout.
- No VAT, discounts or shipping lines. SKUs are checked for format only, not against a product catalogue. No duplicate-order detection.
- The injection guard is a pattern list. Paraphrases, other languages or encodings it does not normalise will get past it. False positives are possible and go to review, which is the safe direction.
- No authentication, persistence, retries or rate limiting around the LLM call.

## Layout

```
orderflow/            pipeline package (about 800 lines, 660 non-blank)
  parsers.py          files -> Documents (strict CSV/XML mapping with source locations)
  extractors.py       RuleExtractor, LLMExtractor, extractor selection
  evidence.py         source evidence and line numbers for free-text extraction
  guard.py            prompt-injection tripwire
  validate.py         rules, amount/date parsing, OrderRecord construction
  pipeline.py         orchestration and JSON output
  __main__.py         CLI and summary table
  data/customers.csv  fictional customer master data
samples/              four fictional input documents
tests/                pytest suite, offline
REVIEW.md             review objections and how each was handled
```

## License

MIT, see `LICENSE`.

## How this was built

Built with AI coding agents and revised following independent adversarial reviews (see `REVIEW.md` for fixes and their regression tests). The original specification is not published here. All sample data and fixtures are synthetic. It is a prototype, not production software.
