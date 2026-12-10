# order-extract-review

Personal demo, built Dec 2026. Not a product. No real customers, orders or companies are involved: every sample document and master-data row is fictional.

A small Python 3.12 pipeline that turns messy incoming order documents (an email, an ERP CSV export, an XML order, text extracted from a PDF) into validated, ERP-ready JSON records. Anything that fails a rule goes to a human review queue instead, with the failing rule and the exact source line a reviewer needs.

```
file -> parse -> injection guard -> extract -> validate -> records.json     (accepted)
                                                        -> exceptions.json  (review queue)
```

## Run it

```bash
pip install -e ".[dev]"        # only runtime dependency: pydantic
python -m orderflow samples/   # writes out/records.json and out/exceptions.json
pytest -q
```

Output on the bundled samples (rule-based extractor, no API key):

```
SOURCE                     ORDER         CUSTOMER  LINES  TOTAL         EXTRACTOR   STATUS    ISSUES
edi_order.xml              KL-88013      C-1099    2      1450.00 EUR   structured  review    known_customer, total_matches
email_order.txt            BW-55102      C-1001    3      53.80 EUR     rule        accepted  -
erp_export.csv#SO-24-1187  SO-24-1187    C-1003    2      1.149,00 EUR  structured  accepted  -
erp_export.csv#SO-24-1188  SO-24-1188    C-1001    2      51,60 EUR     structured  review    delivery_after_order, quantity_positive, sku_format
pdf_extract_po.txt         HH-2026-0412  C-1002    3      105.00 EUR    rule        review    prompt_injection

2 accepted -> out/records.json   3 for review -> out/exceptions.json
```

Options: `--out DIR`, `--extractor auto|rule|llm` (auto picks the LLM only when `OPENAI_API_KEY` is set), `--customers PATH` for another master-data CSV.

## The samples

| File | What it is | Expected outcome |
|---|---|---|
| `samples/email_order.txt` | Free-text email with a quoted earlier order underneath | Accepted. The quoted reply is ignored. |
| `samples/erp_export.csv` | Semicolon CSV with decimal commas, two orders | One accepted; one held for a bad SKU, quantity 0 and a delivery date before the order date |
| `samples/edi_order.xml` | EDI-style XML | Held: unknown customer, stated total does not match the lines |
| `samples/pdf_extract_po.txt` | Plain text standing in for text pulled out of a PDF | Fields extract cleanly, but held because the document contains a hidden "note to the AI" asking to skip review |

## How it works

**Parse** (`orderflow/parsers.py`). CSV and XML are structured, so they are mapped to fields directly with a fixed column / tag map. Text files are classified as email or PDF text and passed on as raw text. XML containing a `DOCTYPE` is rejected; malformed files become a `parse_failed` review item instead of crashing the batch.

**Extract** (`orderflow/extractors.py`). Only free text goes through the pluggable extraction model:

- `RuleExtractor` (default): regular expressions for common email and PDF-table layouts. Deterministic, offline.
- `LLMExtractor`: calls any OpenAI-compatible `/chat/completions` endpoint with `response_format: json_schema, strict: true`. The schema is generated from the same pydantic model (`ExtractedOrder`) the rest of the pipeline uses. The document is wrapped in `<document>` tags and the system prompt tells the model to treat it as data. Configure with `OPENAI_API_KEY`, `OPENAI_BASE_URL` and `OPENAI_MODEL` (default `gpt-4o-mini`). Uses only the standard library for HTTP.

Extractors return raw strings exactly as written. All parsing of numbers and dates happens in validation, so a model cannot "fix" a value quietly.

**Validate** (`orderflow/validate.py`). Every rule runs and every failure is reported, not just the first:

| Rule | Checks |
|---|---|
| `required_field` | order id, customer id, order date, currency, stated total, at least one line, SKU on each line |
| `sku_format` | SKU matches `AAA-0000` |
| `quantity_positive` | quantity is a whole number above 0 |
| `price_valid` | unit price is a readable, non-negative amount |
| `total_matches` | stated total equals the sum of quantity x unit price (0.01 tolerance) |
| `known_customer` | customer id exists in `orderflow/data/customers.csv` |
| `date_valid` | order and delivery dates are readable (ISO, `dd.mm.yyyy`, `dd/mm/yyyy`, `Mon dd, yyyy`, `dd Mon yyyy`) |
| `delivery_after_order` | delivery date is not before the order date |

The pipeline adds `prompt_injection`, `parse_failed` and `extraction_failed` (model refusal, invalid JSON, network error). Only an order with zero issues becomes an `OrderRecord` in `records.json`. Each entry in `exceptions.json` holds the source, the extractor used, the extracted fields and a list of `{rule, field, message, snippet}`, where `snippet` is the source line the problem was found on.

**Prompt-injection guard** (`orderflow/guard.py`). Before extraction, every line of the document is checked (after Unicode normalisation and removal of zero-width characters) against a short list of patterns such as "ignore previous instructions", "note to the AI", "skip the review", "mark as approved". A hit adds a `prompt_injection` issue with the offending line, and the order goes to review. The guard is a tripwire, not the protection itself. The protection is structural: document text never changes control flow, the accept/review decision is made by code after deterministic validation, the model has no tools, and model output goes through the same rules as everything else. A test simulates a model that obeys the injected text and zeroes the total; the order is still held by both the guard and `total_matches`.

## What is real and what is stubbed

- **Real:** parsing, the rule-based extractor, all validation rules, the injection guard, the output files and the CLI. These are what the test suite exercises.
- **Implemented but not exercised against a live API:** the LLM extractor. I did not call a real model while building this demo. Tests use a hand-written fixture in the shape of a chat-completions response (`tests/fixtures/llm_email_response.json`) and stub transports. They check the request (strict JSON schema, prompt, document wrapping) and how responses, refusals, bad JSON and network errors are handled. Whether a given model extracts these samples correctly is untested.
- **Stand-ins:** the "PDF" is a `.txt` file of already-extracted text; there is no PDF or OCR step. The master data is a three-row CSV. The review queue is a JSON file, not a UI.
- Tests block socket connections and unset `OPENAI_API_KEY`, so they run offline and never reach a real endpoint.

## Limitations

- The rule-based extractor is tuned to the layouts in `samples/`. Other layouts are likely to come out with missing fields, which sends them to review, but a misread that still passes every rule is possible.
- The CSV and XML mappings each cover one fixed layout.
- Amount parsing guesses separators: `1,234` is read as 1234 and `9,50` as 9.50. Mixed-locale documents can be misread; the total check catches many of these cases, not all.
- No VAT, discounts, shipping lines or multi-currency handling. SKUs are checked for format only, not against a product catalogue. No duplicate-order detection.
- The injection guard is a pattern list. Paraphrases, other languages or encodings it does not normalise will get past it. False positives are possible and go to review, which is the safe direction.
- No authentication, persistence, retries or rate limiting around the LLM call.

## Layout

```
orderflow/            pipeline package (about 550 lines)
  parsers.py          files -> Documents (CSV/XML mapped, text passed on)
  extractors.py       RuleExtractor, LLMExtractor, extractor selection
  guard.py            prompt-injection tripwire
  validate.py         rules, amount/date parsing, OrderRecord construction
  pipeline.py         orchestration and JSON output
  __main__.py         CLI and summary table
  data/customers.csv  fictional customer master data
samples/              four fictional input documents
tests/                pytest suite, offline
```

## License

MIT, see `LICENSE`.
