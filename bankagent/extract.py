"""Two independent extractors.

* rules:  regular expressions written for the standard wording of ICICI Bank releases.
          Deterministic and free, but breaks if the wording changes.
* claude: Claude reads the release and returns every metric through a forced tool call,
          with the exact quote and location it came from. Handles new wording and other
          banks, but must be checked (see validate.py).

Running both and comparing them is the main safeguard: a number is only accepted
automatically when both agree and every check passes.
"""
import os
import re
from dataclasses import asdict, dataclass

from .ingest import Chunk, full_text, to_number
from .schema import METRICS, QUARTER_PATTERN

DEFAULT_MODEL = os.environ.get("BANKAGENT_MODEL", "claude-sonnet-5-5")


@dataclass
class Extraction:
    metric: str
    value: float
    unit: str
    loc: str
    quote: str
    extractor: str
    prior_year: float | None = None
    stated_yoy_pct: float | None = None
    prev_quarter: float | None = None

    def to_dict(self):
        return asdict(self)


def find_quarter(chunks: list[Chunk]) -> str | None:
    for c in chunks:
        m = re.search(QUARTER_PATTERN, c.text)
        if m:
            return m.group(1)
    return None


# ------------------------------------------------------------------ rules

def extract_rules(chunks: list[Chunk]) -> dict[str, Extraction]:
    out: dict[str, Extraction] = {}
    for key, (_label, unit, _rng, pattern) in METRICS.items():
        for c in chunks:
            m = re.search(pattern, c.text, flags=re.IGNORECASE)
            if not m:
                continue
            g = m.groupdict()
            value = to_number(g["v"])
            if g.get("sign", "").lower() == "loss":
                value = -value
            out[key] = Extraction(
                metric=key, value=value, unit=unit, loc=c.loc, quote=m.group(0), extractor="rules",
                prior_year=to_number(g["p"]) if g.get("p") else None,
                stated_yoy_pct=float(g["g"]) if g.get("g") else None,
                prev_quarter=float(g["q"]) if g.get("q") else None,
            )
            break
    return out


# ------------------------------------------------------------------ Claude

TOOL = {
    "name": "record_metrics",
    "description": "Record the financial metrics found in a bank's quarterly results release.",
    "input_schema": {
        "type": "object",
        "properties": {
            "quarter": {"type": "string", "description": "Quarter label as written, e.g. Q2-2027"},
            "metrics": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "metric": {"type": "string", "enum": list(METRICS)},
                        "value": {"type": "number"},
                        "prior_year_value": {"type": ["number", "null"]},
                        "stated_yoy_growth_pct": {"type": ["number", "null"]},
                        "previous_quarter_value": {"type": ["number", "null"]},
                        "location": {"type": "string",
                                     "description": "The bracketed location label, e.g. 'page 2' or 'para 14'"},
                        "quote": {"type": "string",
                                  "description": "The exact words from the release that contain the value, copied verbatim"},
                    },
                    "required": ["metric", "value", "location", "quote"],
                },
            },
        },
        "required": ["quarter", "metrics"],
    },
}

SYSTEM = """You extract figures from a bank's quarterly results release for an analyst's model.
Rules:
- Use only numbers that appear in the release. Never calculate, estimate or fill gaps; if a metric is not stated, leave it out.
- Report the standalone bank's figures for the latest quarter, not the half-year, the full year or the consolidated group.
- Amounts are in INR crore, written as plain numbers without commas (₹ 18,31,580 crore -> 1831580).
- Ratios are in percent as plain numbers (4.18% -> 4.18).
- A treasury loss is a negative number.
- 'quote' must be copied character for character from the release and must contain the value.
- 'location' must be the bracketed label above the text where the quote appears.
Metric definitions:
""" + "\n".join(f"- {k}: {v[0]} ({v[1]})" for k, v in METRICS.items())


def extract_claude(chunks: list[Chunk], client=None, model: str = DEFAULT_MODEL) -> tuple[str | None, dict[str, Extraction]]:
    """Call Claude with a forced tool call. `client` can be injected for testing."""
    if client is None:
        import anthropic  # imported here so offline runs don't need the package or a key
        client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
    resp = client.messages.create(
        model=model,
        max_tokens=4000,
        system=SYSTEM,
        tools=[TOOL],
        tool_choice={"type": "tool", "name": "record_metrics"},
        messages=[{"role": "user", "content": "Results release:\n\n" + full_text(chunks)}],
    )
    block = next(b for b in resp.content if getattr(b, "type", None) == "tool_use")
    data = block.input
    out: dict[str, Extraction] = {}
    for item in data.get("metrics", []):
        key = item["metric"]
        if key not in METRICS or key in out:
            continue
        out[key] = Extraction(
            metric=key, value=float(item["value"]), unit=METRICS[key][1],
            loc=item.get("location", ""), quote=item.get("quote", ""), extractor="claude",
            prior_year=item.get("prior_year_value"),
            stated_yoy_pct=item.get("stated_yoy_growth_pct"),
            prev_quarter=item.get("previous_quarter_value"),
        )
    return data.get("quarter"), out
