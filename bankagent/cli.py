"""Run the earnings agent on one results release.

  python -m bankagent.cli --source data/release.pdf            # offline: rules only, no API key
  python -m bankagent.cli --source data/release.pdf --live     # Claude + rules cross-check
"""
import argparse
import csv
import os
from pathlib import Path

from . import extract, ingest, model_update, note, store, validate
from .schema import METRICS


def run(source: str, model_file: str, db: str, out_dir: str, live: bool = False,
        bank: str = "ICICI", client=None) -> dict:
    chunks = ingest.load(source)
    quarter = extract.find_quarter(chunks)
    rules = extract.extract_rules(chunks)
    claude = None
    if live:
        q2, claude = extract.extract_claude(chunks, client=client)
        quarter = quarter or q2
    if not quarter:
        raise SystemExit("Could not find the quarter label (e.g. Q2-2027) in the release.")

    results, cross = validate.validate(chunks, rules, claude, live)
    con = store.connect(db)
    previous = store.previous_quarter(con, bank, quarter)
    notable = validate.notable_moves(results, previous)
    store.save(con, bank, quarter, results, os.path.basename(source))

    out = Path(out_dir) / quarter
    out.mkdir(parents=True, exist_ok=True)

    with open(out / "metrics.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["metric", "label", "value", "unit", "status", "extractor", "location", "quote"])
        for k, r in results.items():
            e = r.extraction
            w.writerow([k, METRICS[k][0], r.value, METRICS[k][1], r.status,
                        e.extractor if e else "", e.loc if e else "", e.quote if e else ""])

    # model update: only usable figures, full history from the database
    hist = store.history(con, bank)
    rows = con.execute("SELECT quarter, metric, status, quote FROM quarterly_metrics WHERE bank=?", (bank,)).fetchall()
    statuses = {(q, m): s for q, m, s, _ in rows}
    quotes = {(q, m): qt for q, m, _, qt in rows}
    model_out = out / f"ICICI_Bank_Model_{quarter}.xlsx"
    model_update.update(model_file, str(model_out), hist, statuses, quotes)
    recalc = model_update.recalc(str(model_out))
    model_vals = model_update.read_outputs(str(model_out)) if recalc and recalc.get("status") == "success" else None

    facts = note.build_facts(quarter, results, notable, model_vals)
    text = note.claude_note(facts, client=client) if live else note.template_note(facts)
    bad = note.ungrounded_numbers(text, facts)
    (out / "earnings_note.md").write_text(text, encoding="utf-8")

    report = review_report(quarter, source, results, cross, notable, bad, live, recalc)
    (out / "review_report.md").write_text(report, encoding="utf-8")
    con.close()
    return {"quarter": quarter, "results": results, "cross": cross, "ungrounded": bad,
            "out": str(out), "model_values": model_vals, "recalc": recalc}


def review_report(quarter, source, results, cross, notable, bad, live, recalc) -> str:
    counts = {s: sum(r.status == s for r in results.values()) for s in ("PASS", "REVIEW", "FAIL", "MISSING")}
    L = [f"# Review report: {quarter}", "",
         f"Source: `{os.path.basename(source)}`  ",
         f"Mode: {'Claude + rules cross-check' if live else 'offline (rules only)'}  ",
         f"Result: {counts['PASS']} passed, {counts['REVIEW']} to review, {counts['FAIL']} failed, "
         f"{counts['MISSING']} not found", "",
         "## Metrics", "", "| Metric | Value | Status | Where | Failed checks |", "|---|---|---|---|---|"]
    for k, r in results.items():
        failed = "; ".join(f"{n} ({d})" for n, ok, d in r.checks if not ok) or "-"
        val = "-" if r.value is None else f"{r.value:,.2f}".rstrip("0").rstrip(".")
        loc = r.extraction.loc if r.extraction else "-"
        L.append(f"| {METRICS[k][0]} | {val} | {r.status} | {loc} | {failed} |")
    L += ["", "## Cross-checks", ""]
    for name, ok, detail in cross:
        mark = "n/a" if ok is None else ("OK" if ok else "**FAILED**")
        L.append(f"- {mark}: {name} ({detail})")
    L += ["", "## Notable moves", ""] + ([f"- {n}" for n in notable] or ["- None"])
    L += ["", "## Earnings note check", ""]
    L.append("- Every number in the note traces back to a validated figure." if not bad
             else f"- **Numbers not found in the validated data:** {', '.join(bad)}. Edit the note before using it.")
    L += ["", "## Model", ""]
    if recalc is None:
        L.append("- Model updated. Open it in Excel to recalculate (no LibreOffice recalc configured).")
    else:
        L.append(f"- Model updated and recalculated: {recalc.get('status')}, "
                 f"{recalc.get('total_errors', 0)} formula errors.")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Bank earnings agent")
    ap.add_argument("--source", required=True, help="Results release: PDF, text or saved HTML")
    ap.add_argument("--model-file", default="model/ICICI_Bank_Model.xlsx")
    ap.add_argument("--db", default="bank_metrics.db")
    ap.add_argument("--out", default="outputs")
    ap.add_argument("--live", action="store_true", help="Use Claude (needs ANTHROPIC_API_KEY)")
    a = ap.parse_args()
    res = run(a.source, a.model_file, a.db, a.out, a.live)
    print((Path(res["out"]) / "review_report.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
