"""Tests for the earnings agent. Run with: python -m pytest -q

Claude is replaced by a fake client here, so the tests need no API key. They check that
the safeguards catch the mistakes an LLM can make: invented numbers, misquoted sources,
wrong locations and numbers in the note that are not in the data.
"""
import copy
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from bankagent import extract, ingest, note, store, validate
from bankagent.cli import run

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "icici_q2fy27_release_excerpt.txt"
MODEL = ROOT / "model" / "ICICI_Bank_Model.xlsx"

EXPECTED = {"nii": 25339, "nim": 4.18, "nonint": 8277, "fee": 7795, "opex": 12811, "cop": 20805,
            "provisions": 851, "treasury": -230, "pbt_xt": 19954, "pbt": 19724, "pat": 14843,
            "advances": 1831580, "deposits": 2049874, "casa": 35.8, "gnpa": 1.20, "nnpa": 0.30,
            "pcr": 75.0, "car": 16.68, "cet1": 16.01}


class FakeClaude:
    """Stands in for anthropic.Anthropic(): returns a tool call or a text note."""

    def __init__(self, metrics, note_text="Note."):
        self.metrics, self.note_text = metrics, note_text
        self.messages = self

    def create(self, **kw):
        if "tools" in kw:
            block = SimpleNamespace(type="tool_use", input={"quarter": "Q2-2027", "metrics": self.metrics})
        else:
            block = SimpleNamespace(type="text", text=self.note_text)
        return SimpleNamespace(content=[block])


@pytest.fixture
def chunks():
    return ingest.load(str(SRC))


def honest_claude_output(chunks):
    """What a correct Claude answer looks like: same values and quotes the rules find."""
    rules = extract.extract_rules(chunks)
    return [{"metric": k, "value": e.value, "location": e.loc, "quote": e.quote,
             "prior_year_value": e.prior_year, "stated_yoy_growth_pct": e.stated_yoy_pct,
             "previous_quarter_value": e.prev_quarter} for k, e in rules.items()]


def test_rules_extract_every_metric(chunks):
    rules = extract.extract_rules(chunks)
    assert extract.find_quarter(chunks) == "Q2-2027"
    assert {k: e.value for k, e in rules.items()} == pytest.approx(EXPECTED)


def test_all_checks_pass_on_real_release(chunks):
    results, cross = validate.validate(chunks, extract.extract_rules(chunks), None, live=False)
    assert all(r.status == "PASS" for r in results.values())
    assert all(ok for _, ok, _ in cross)


def test_claude_and_rules_agree(chunks):
    _, claude = extract.extract_claude(chunks, client=FakeClaude(honest_claude_output(chunks)))
    results, _ = validate.validate(chunks, extract.extract_rules(chunks), claude, live=True)
    assert all(r.status == "PASS" for r in results.values())


def test_invented_number_is_rejected(chunks):
    out = honest_claude_output(chunks)
    pat = next(m for m in out if m["metric"] == "pat")
    pat["value"] = 15843  # hallucinated
    pat["quote"] = "Profit after tax increased to ₹ 15,843 crore"  # not in the release
    _, claude = extract.extract_claude(chunks, client=FakeClaude(out))
    results, _ = validate.validate(chunks, extract.extract_rules(chunks), claude, live=True)
    assert results["pat"].status == "FAIL"
    failed = [n for n, ok, _ in results["pat"].checks if not ok]
    assert "claude: quote found in source" in failed and "rules and Claude agree" in failed


def test_right_quote_wrong_value_is_rejected(chunks):
    out = honest_claude_output(chunks)
    next(m for m in out if m["metric"] == "nii")["value"] = 21529  # last year's figure, real quote
    _, claude = extract.extract_claude(chunks, client=FakeClaude(out))
    results, _ = validate.validate(chunks, extract.extract_rules(chunks), claude, live=True)
    assert results["nii"].status == "FAIL"


def test_wrong_location_goes_to_review(chunks):
    out = honest_claude_output(chunks)
    next(m for m in out if m["metric"] == "gnpa")["location"] = "para 2"
    _, claude = extract.extract_claude(chunks, client=FakeClaude(out))
    results, _ = validate.validate(chunks, extract.extract_rules(chunks), claude, live=True)
    assert results["gnpa"].status == "REVIEW"


def test_only_claude_found_it_goes_to_review(chunks):
    rules = extract.extract_rules(chunks)
    rules.pop("casa")
    _, claude = extract.extract_claude(chunks, client=FakeClaude(honest_claude_output(chunks)))
    results, _ = validate.validate(chunks, rules, claude, live=True)
    assert results["casa"].status == "REVIEW"


def test_accounting_identity_catches_typo(chunks):
    bad = copy.deepcopy(chunks)
    for c in bad:  # a typo in the release text: opex 12,811 -> 12,911
        c.text = c.text.replace("₹ 12,811 crore", "₹ 12,911 crore")
    results, cross = validate.validate(bad, extract.extract_rules(bad), None, live=False)
    assert results["cop"].status == "REVIEW"
    assert results["opex"].status == "REVIEW"  # stated 8.5% growth no longer matches
    assert any(not ok for name, ok, _ in cross if name.startswith("Core operating profit"))


def test_note_number_check(chunks):
    results, _ = validate.validate(chunks, extract.extract_rules(chunks), None, live=False)
    facts = note.build_facts("Q2-2027", results, [], None)
    good = "Profit after tax rose 20.1% to ₹14,843 crore in Q2-2027; margin 4.18%."
    assert note.ungrounded_numbers(good, facts) == []
    assert note.ungrounded_numbers("Profit rose 25% to ₹15,000 crore.", facts) == ["25", "15,000"]


def test_indian_number_format():
    assert note.fmt_cr(1831580) == "18,31,580"
    assert note.fmt_cr(14843) == "14,843"
    assert note.fmt_cr(-230) == "-230"


def test_pdf_input_gives_page_references(tmp_path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate
    from reportlab.lib.styles import ParagraphStyle
    pdfmetrics.registerFont(TTFont("DejaVu", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
    style = ParagraphStyle("b", fontName="DejaVu", fontSize=9)
    lines = [l for l in SRC.read_text(encoding="utf-8").splitlines() if l.strip()]
    story = []
    for i, line in enumerate(lines):
        story.append(Paragraph(line, style))
        if i == 20:
            story.append(PageBreak())
    pdf = tmp_path / "release.pdf"
    SimpleDocTemplate(str(pdf), pagesize=A4).build(story)
    pchunks = ingest.load(str(pdf))
    # PDF text wraps lines, so join each page into one line for the rules
    for c in pchunks:
        c.text = c.text.replace("\n", " ")
    rules = extract.extract_rules(pchunks)
    assert rules["pat"].value == 14843 and rules["pat"].loc == "page 1"
    assert rules["gnpa"].value == 1.20 and rules["gnpa"].loc == "page 2"


def test_store_orders_quarters(tmp_path):
    con = store.connect(str(tmp_path / "m.db"))
    for q, v in [("Q2-2027", 14843), ("Q4-2026", 13000), ("Q1-2027", 14805)]:
        con.execute("INSERT INTO quarterly_metrics VALUES ('ICICI',?,'pat',?,'INR cr','PASS','rules','f','p','q','t')", (q, v))
    assert list(store.history(con, "ICICI")) == ["Q4-2026", "Q1-2027", "Q2-2027"]
    assert store.previous_quarter(con, "ICICI", "Q2-2027") == {"pat": 14805}


def test_end_to_end_offline(tmp_path):
    res = run(str(SRC), str(MODEL), str(tmp_path / "m.db"), str(tmp_path / "out"), live=False)
    out = Path(res["out"])
    for f in ("metrics.csv", "review_report.md", "earnings_note.md", "ICICI_Bank_Model_Q2-2027.xlsx"):
        assert (out / f).exists()
    assert res["ungrounded"] == []
    rows = sqlite3.connect(tmp_path / "m.db").execute("SELECT COUNT(*) FROM quarterly_metrics").fetchone()[0]
    assert rows == len(EXPECTED)


def test_end_to_end_live_with_fake_claude_flags_bad_note(tmp_path, chunks):
    fake = FakeClaude(honest_claude_output(chunks),
                      note_text="Profit after tax rose 20.1% to ₹14,843 crore, beating estimates by 6%.")
    res = run(str(SRC), str(MODEL), str(tmp_path / "m.db"), str(tmp_path / "out"), live=True, client=fake)
    assert res["ungrounded"] == ["6"]
    report = (Path(res["out"]) / "review_report.md").read_text(encoding="utf-8")
    assert "Numbers not found in the validated data" in report
