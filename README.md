# Bank earnings agent

An AI agent that reads a bank's quarterly results release, extracts the key figures with the exact quote and location behind each one, checks them, loads them into my ICICI Bank valuation model and drafts a short earnings note.

It is built around one rule: **the AI is never trusted on its own.** Every number Claude extracts is checked against the source text, against a second independent extractor and against accounting identities before it reaches the model. Every number in the drafted note must trace back to a checked figure.

## Why

Updating a bank model after results means copying 20 or so figures from a press release into a spreadsheet, checking them and writing a summary. It is slow and easy to get wrong, and an LLM alone is not safe to use for it because it can misread or invent a number. This project shows how to use Claude for the reading while keeping the numbers auditable.

## How it works

```
Results release (PDF / text / HTML)
        │
        ▼
 1. Ingest ─────────── split into located chunks ("page 3", "para 12")
        │
        ├──► 2a. Claude extractor ── forced tool call: value + verbatim quote + location
        └──► 2b. Rules extractor ─── regular expressions for the bank's standard wording
        │
        ▼
 3. Validate ───────── quote is in the source? value is in the quote? both extractors agree?
        │              plausible range? stated YoY growth matches the figures?
        │              core op. profit = NII + other income − opex? PBT bridge adds up?
        ▼
 4. Store ──────────── SQLite: every quarter, every figure, its status and source quote
        │
        ▼
 5. Update model ───── copy of ICICI_Bank_Model.xlsx with a new 'Quarterly' sheet
        │              (source quote in each cell's comment) linked to the valuation check
        ▼
 6. Draft note ─────── Claude writes ~200 words from checked figures only; every number in
                       the note is then checked against the data
```

Each figure ends with a status: **PASS** (load it), **REVIEW** (probably right, a person should look) or **FAIL** (do not use).

| Mistake an LLM can make | How it is caught |
|---|---|
| Invents a number | The quote must appear in the source and contain the value; the rules extractor must agree |
| Takes last year's figure from the right sentence | Rules extractor disagrees, so FAIL |
| Cites the wrong page | Quote found elsewhere, so REVIEW |
| Typo in the release or a misread digit | Accounting identities and stated growth rates no longer reconcile |
| Adds a number to the note that isn't in the data | Note check lists it in the review report |

The agent **never changes forecast assumptions**. It shows how the quarter compares with them (for example, credit cost assumed vs actual) and leaves that judgement to the analyst.

## Run it

```bash
pip install -r requirements.txt

# Offline: rules only, no API key needed
python -m bankagent.cli --source data/icici_q2fy27_release_excerpt.txt

# With Claude (Anthropic API key needed)
export ANTHROPIC_API_KEY=...
python -m bankagent.cli --source data/<release>.pdf --live
```

For a new quarter, download the "Performance Review" PDF from ICICI Bank's news room and pass it as `--source`. Outputs go to `outputs/<quarter>/`:

- `review_report.md`: status of every figure, failed checks, cross-checks, notable moves
- `metrics.csv`: values with extractor, location and source quote
- `earnings_note.md`: the drafted note
- `ICICI_Bank_Model_<quarter>.xlsx`: the updated model (Excel recalculates on opening)

Run the tests with `python -m pytest -q`. Claude is replaced by a fake client in the tests, which deliberately returns invented numbers, wrong locations and an unsupported claim in the note, to show that each one is caught.

## Result on ICICI Bank Q2-FY27 (quarter to 30 Sep 2026)

- All 19 figures passed every check, and all three P&L identities reconcile exactly. For example, core operating profit of ₹20,805 crore = NII ₹25,339 + non-interest income ₹8,277 − operating expenses ₹12,811.
- Notable moves flagged: margin down 18 bp quarter on quarter to 4.18%, gross NPA ratio down 18 bp to 1.20%.
- Against the model: actual quarterly profit is 7.9% above the model's FY27E run-rate. The main reason is credit cost, about 0.19% annualised against 0.45% assumed. The forecast is cautious, and whether to change it is a judgement call, not something the agent decides.

See `outputs/Q2-2027/` for the full output.

## Limitations

- The rules extractor is written for ICICI Bank's release wording. For another bank, Claude still works, but figures found only by Claude go to REVIEW until rules are added.
- Standalone figures only. The consolidated group and subsidiaries are not covered.
- The live Claude path is tested with a fake client. Run it with your own API key to see Claude's actual output.
- Public data only. Don't send confidential documents to an external AI service without your employer's approval.

*Learning project based on public company releases. Not investment advice.*
