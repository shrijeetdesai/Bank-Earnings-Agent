"""Draft a short earnings note from validated figures only, then check every number in it.

The agent never changes the model's forecast assumptions. It reports what the quarter
shows against those assumptions and leaves the decision to the analyst.
"""
import json
import re

from .extract import DEFAULT_MODEL
from .schema import METRICS
from .validate import numbers_in


def build_facts(quarter: str, results: dict, notable: list[str], model: dict | None) -> dict:
    usable = {k: r for k, r in results.items() if r.value is not None and r.status in ("PASS", "REVIEW")}
    metrics = {}
    for k, r in usable.items():
        e = r.extraction
        metrics[k] = {"label": METRICS[k][0], "value": r.value, "unit": METRICS[k][1],
                      "stated_yoy_growth_pct": e.stated_yoy_pct, "prior_year_value": e.prior_year,
                      "previous_quarter_value": e.prev_quarter, "status": r.status}
    facts = {"bank": "ICICI Bank (standalone)", "quarter": quarter, "metrics": metrics,
             "notable_moves": notable}
    if "provisions" in usable and "advances" in usable:
        facts["annualised_credit_cost_pct"] = round(usable["provisions"].value * 4 / usable["advances"].value * 100, 2)
    if model:
        facts["model"] = {
            "fy27e_credit_cost_assumed_pct": round(model["fy27e_credit_cost"] * 100, 2),
            "fy27e_quarterly_pat_run_rate_inr_cr": round(model["fy27e_quarterly_pat"]),
            "model_run_rate_vs_actual_pct": round(model["runrate_gap"] * 100, 1),
            "value_per_share_inr": round(model["value_per_share"]),
            "share_price_inr": model["share_price"],
            "implied_upside_pct": round(model["upside"] * 100, 1),
            "fy27e_nii_to_avg_advances_assumed_pct": round(model["fy27e_nii_to_adv"] * 100, 2),
        }
    return facts


def allowed_numbers(facts: dict) -> list[float]:
    nums = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, (int, float)) and not isinstance(x, bool):
            nums.append(abs(float(x)))
        elif isinstance(x, str):
            nums.extend(numbers_in(x))
    walk(facts)
    return nums


def ungrounded_numbers(note: str, facts: dict) -> list[str]:
    """Numbers in the note that cannot be traced to the facts (allowing for rounding)."""
    text = re.sub(r"\bQ[1-4]-\d{4}\b|\bFY\d{2}E?\b|\b20\d{2}\b", " ", note)
    allowed = allowed_numbers(facts)
    bad = []
    for tok in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        n = float(tok.replace(",", ""))
        ok = any(abs(n - a) <= max(0.051, 0.006 * a) for a in allowed)
        if not ok:
            bad.append(tok)
    return bad


def fmt_cr(v: float) -> str:
    """Indian digit grouping: 1831580 -> 18,31,580."""
    s = f"{abs(v):.0f}"
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    out = ",".join(groups + [tail]) if groups else tail
    return ("-" if v < 0 else "") + out


def pct(v) -> str:
    return f"{v:.2f}%"


def template_note(facts: dict) -> str:
    m = facts["metrics"]
    q = facts["quarter"]

    def has(*keys):
        return all(k in m for k in keys)

    lines = [f"# {facts['bank']}: {q} earnings update", ""]
    p = []
    if has("pat"):
        p.append(f"Profit after tax rose {m['pat']['stated_yoy_growth_pct']}% year on year to ₹{fmt_cr(m['pat']['value'])} crore.")
    if has("nii", "nim"):
        prev = m["nim"]["previous_quarter_value"]
        link = "but" if prev and m["nim"]["value"] < prev else "and"
        p.append(f"Net interest income grew {m['nii']['stated_yoy_growth_pct']}% to ₹{fmt_cr(m['nii']['value'])} crore, "
                 f"{link} the net interest margin was {pct(m['nim']['value'])}"
                 + (f", {'down' if m['nim']['value'] < prev else 'up'} from {pct(prev)} last quarter." if prev else "."))
    if has("fee", "opex"):
        fee_g, opex_g = m["fee"]["stated_yoy_growth_pct"], m["opex"]["stated_yoy_growth_pct"]
        trend = "slower than" if opex_g < fee_g else "faster than"
        p.append(f"Fee income grew {fee_g}% and operating expenses {opex_g}%, so costs grew {trend} fees.")
    lines += [" ".join(p), ""]
    if has("gnpa", "nnpa"):
        g, gp = m["gnpa"]["value"], m["gnpa"]["previous_quarter_value"]
        a = f"The gross NPA ratio was {pct(g)}"
        if gp:
            a = (f"Asset quality {'improved' if g < gp else 'weakened'}: " + a[0].lower() + a[1:]
                 + f" (from {pct(gp)} last quarter)")
        a += f" and the net NPA ratio {pct(m['nnpa']['value'])}."
        if has("provisions") and "annualised_credit_cost_pct" in facts:
            a += (f" Provisions were only ₹{fmt_cr(m['provisions']['value'])} crore, an annualised credit cost of about "
                  f"{pct(facts['annualised_credit_cost_pct'])} of loans.")
        lines += [a, ""]
    if has("advances", "deposits"):
        lines += [f"Loans grew {m['advances']['stated_yoy_growth_pct']}% and deposits "
                  f"{m['deposits']['stated_yoy_growth_pct']}% year on year. Check the release for one-off "
                  "drivers before reading this as underlying growth.", ""]
    if "model" in facts:
        mo = facts["model"]
        lines += ["## What this means for my model", ""]
        gap = mo["model_run_rate_vs_actual_pct"]
        lines.append(f"- The model's FY27E profit implies about ₹{fmt_cr(mo['fy27e_quarterly_pat_run_rate_inr_cr'])} crore a quarter, "
                     f"{abs(gap)}% {'below' if gap < 0 else 'above'} this quarter's actual profit.")
        if "annualised_credit_cost_pct" in facts:
            assumed, actual = mo["fy27e_credit_cost_assumed_pct"], facts["annualised_credit_cost_pct"]
            view = "cautious" if assumed > actual else "optimistic"
            lines.append(f"- I assume a credit cost of {pct(assumed)} for FY27E against about {pct(actual)} "
                         f"this quarter, so the forecast is {view} on provisions.")
        if has("nim") and m["nim"]["previous_quarter_value"] and m["nim"]["value"] < m["nim"]["previous_quarter_value"]:
            lines.append(f"- The margin fell to {pct(m['nim']['value'])}. Check that the FY27E assumption for NII / average "
                         f"advances ({pct(mo['fy27e_nii_to_avg_advances_assumed_pct'])}) still holds.")
        lines.append(f"- The model's value of ₹{fmt_cr(mo['value_per_share_inr'])} per share against a price of "
                     f"₹{mo['share_price_inr']:,.2f} is unchanged: the agent does not change forecast assumptions. "
                     "Whether to raise the profit forecast is the analyst's decision.")
    lines += ["", "*Drafted automatically from validated figures. Not investment advice.*"]
    return "\n".join(lines) + "\n"


NOTE_SYSTEM = """You write a short earnings note for an analyst, in plain British English.
Use ONLY the numbers in the JSON facts provided; do not calculate new numbers or add outside knowledge.
Structure: a title line, two short paragraphs on the quarter (profit and margin; asset quality and growth),
then a section 'What this means for my model' with 3-4 bullets comparing the quarter with the model.
About 200 words. No buy/sell recommendation. Do not say the model has been changed: it has not."""


def claude_note(facts: dict, client=None, model: str = DEFAULT_MODEL) -> str:
    if client is None:
        import anthropic
        client = anthropic.Anthropic()
    resp = client.messages.create(
        model=model, max_tokens=1200, system=NOTE_SYSTEM,
        messages=[{"role": "user", "content": "Facts (JSON):\n" + json.dumps(facts, indent=1)}],
    )
    return "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
