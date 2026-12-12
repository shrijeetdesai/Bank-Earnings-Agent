"""Checks that decide whether an extracted number can be trusted.

Status for each metric:
  PASS    every check passed; safe to load into the model
  REVIEW  probably right but a person should look (e.g. only one extractor found it)
  FAIL    do not use: quote not in the source, value not in the quote, out of range,
          or the two extractors disagree
"""
import re
from dataclasses import dataclass, field

from .extract import Extraction
from .ingest import Chunk, normalise
from .schema import IDENTITIES, METRICS

GROWTH_TOL_PP = 0.15   # stated vs recomputed YoY growth, percentage points
AGREE_TOL = 0.005      # rules vs Claude, relative difference


@dataclass
class MetricResult:
    metric: str
    value: float | None
    status: str
    extraction: Extraction | None
    checks: list = field(default_factory=list)  # (check name, passed, detail)

    def add(self, name, ok, detail=""):
        self.checks.append((name, ok, detail))


def numbers_in(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]


def grounded(ext: Extraction, chunks: list[Chunk]) -> tuple[bool, bool]:
    """(quote found anywhere in the source, quote found at the stated location)."""
    q = normalise(ext.quote)
    if not q:
        return False, False
    at_loc = any(c.loc == ext.loc and q in normalise(c.text) for c in chunks)
    anywhere = at_loc or any(q in normalise(c.text) for c in chunks)
    return anywhere, at_loc


def check_metric(key: str, rules: Extraction | None, claude: Extraction | None,
                 chunks: list[Chunk], live: bool) -> MetricResult:
    primary = claude or rules
    if primary is None:
        return MetricResult(key, None, "MISSING", None, [("found in release", False, "no extractor found it")])
    res = MetricResult(key, primary.value, "PASS", primary)
    fail = review = False

    for ext in [e for e in (rules, claude) if e is not None]:
        anywhere, at_loc = grounded(ext, chunks)
        res.add(f"{ext.extractor}: quote found in source", anywhere, ext.loc)
        fail |= not anywhere
        if anywhere and not at_loc:
            res.add(f"{ext.extractor}: quote at stated location", False, f"stated {ext.loc}")
            review = True
        in_quote = any(abs(n - abs(ext.value)) < 1e-6 for n in numbers_in(ext.quote))
        res.add(f"{ext.extractor}: value appears in quote", in_quote, f"{ext.value:g}")
        fail |= not in_quote

    lo, hi = METRICS[key][2]
    in_range = lo <= primary.value <= hi
    res.add("plausible range", in_range, f"{lo:g} to {hi:g}")
    fail |= not in_range

    if rules and claude:
        rel = abs(rules.value - claude.value) / max(abs(rules.value), 1e-9)
        agree = rel <= AGREE_TOL
        res.add("rules and Claude agree", agree, f"rules {rules.value:g} vs Claude {claude.value:g}")
        fail |= not agree
    elif live:
        res.add("found by both extractors", False, f"only {primary.extractor}")
        review = True

    if primary.prior_year and primary.stated_yoy_pct is not None:
        calc = (primary.value / primary.prior_year - 1) * 100
        ok = abs(calc - primary.stated_yoy_pct) <= GROWTH_TOL_PP
        res.add("stated YoY growth matches figures", ok, f"stated {primary.stated_yoy_pct:.1f}% vs calc {calc:.1f}%")
        review |= not ok

    res.status = "FAIL" if fail else ("REVIEW" if review else "PASS")
    return res


def validate(chunks, rules: dict, claude: dict | None, live: bool):
    keys = list(METRICS)
    results = {k: check_metric(k, rules.get(k), (claude or {}).get(k), chunks, live) for k in keys}
    vals = {k: r.value for k, r in results.items() if r.value is not None and r.status != "FAIL"}

    cross = []
    for name, fn, target, tol in IDENTITIES:
        try:
            expected = fn(vals)
        except KeyError:
            cross.append((name, None, "not enough data"))
            continue
        if target not in vals:
            cross.append((name, None, "not enough data"))
            continue
        ok = abs(expected - vals[target]) <= tol
        cross.append((name, ok, f"calculated {expected:,.0f} vs reported {vals[target]:,.0f}"))
        if not ok:
            results[target].status = "REVIEW" if results[target].status == "PASS" else results[target].status
            results[target].add("accounting identity", False, name)

    pairs = [("Net NPA below gross NPA", "nnpa", "gnpa"), ("CET-1 within total capital", "cet1", "car"),
             ("Fee income within non-interest income", "fee", "nonint"), ("PAT below PBT", "pat", "pbt")]
    for name, small, big in pairs:
        if small in vals and big in vals:
            cross.append((name, vals[small] <= vals[big], f"{vals[small]:,.2f} vs {vals[big]:,.2f}"))
    if "pat" in vals and "pbt" in vals and vals["pbt"]:
        rate = 1 - vals["pat"] / vals["pbt"]
        cross.append(("Implied tax rate 15-35%", 0.15 <= rate <= 0.35, f"{rate:.1%}"))
    return results, cross


def notable_moves(results: dict, previous: dict | None = None) -> list[str]:
    """Quarter-on-quarter moves worth mentioning in the note (not data errors)."""
    notes = []
    thresholds = {"nim": 0.10, "gnpa": 0.10, "nnpa": 0.05}
    for key, th in thresholds.items():
        r = results.get(key)
        if not r or r.value is None or r.status == "FAIL":
            continue
        prev = r.extraction.prev_quarter if r.extraction else None
        if prev is None and previous:
            prev = previous.get(key)
        if prev is None:
            continue
        delta = r.value - prev
        if abs(delta) >= th:
            direction = "up" if delta > 0 else "down"
            notes.append(f"{METRICS[key][0]} {direction} {abs(delta) * 100:.0f} bp quarter on quarter "
                         f"({prev:.2f}% to {r.value:.2f}%)")
    return notes
