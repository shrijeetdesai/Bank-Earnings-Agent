"""The metrics the agent extracts from a bank's quarterly results release.

Each metric has a unit, a plausible range (used as a sanity check, not a forecast),
and a regular expression for the rule-based extractor. The patterns follow the
standard wording of ICICI Bank's "Performance Review" releases. Named groups:
  v = value this quarter, g = stated year-on-year growth (%),
  p = prior-year value, q = previous-quarter value.
"""

AMT = r"₹ ?(?P<v>[\d,]+(?:\.\d+)?) crore"
PRIOR = r"₹ ?(?P<p>[\d,]+(?:\.\d+)?) crore"
GROW = r"\w+ by (?P<g>[\d.]+)%"
ANY = r"[^\n]*?"  # stay within one line/paragraph (decimals make '.' unusable as a stop)

METRICS = {
    # key: (label, unit, (low, high), rule pattern)
    "nii": ("Net interest income", "INR cr", (1_000, 500_000),
            rf"Net interest income \(NII\) {GROW} year-on-year to {AMT}{ANY}from {PRIOR}"),
    "nim": ("Net interest margin", "%", (2.0, 6.5),
            r"Net interest margin was (?P<v>[\d.]+)% in Q\d-\d{4} compared to (?P<q>[\d.]+)% in Q\d-\d{4}"),
    "nonint": ("Non-interest income excl. treasury", "INR cr", (100, 200_000),
               rf"Non-interest income, excluding treasury, {GROW} year-on-year to {AMT}{ANY}from {PRIOR}"),
    "fee": ("Fee income", "INR cr", (100, 200_000),
            rf"Fee income {GROW} year-on-year to {AMT}{ANY}from {PRIOR}"),
    "opex": ("Operating expenses", "INR cr", (100, 300_000),
             rf"Operating expenses {GROW} year-on-year to {AMT}{ANY}from {PRIOR}"),
    "cop": ("Core operating profit", "INR cr", (100, 300_000),
            rf"Core operating profit {GROW} year-on-year to {AMT}{ANY}from {PRIOR}"),
    "provisions": ("Provisions (excl. tax)", "INR cr", (0, 100_000),
                   rf"Provisions \(excluding provision for tax\) were {AMT}{ANY}compared to {PRIOR}"),
    "treasury": ("Treasury income", "INR cr", (-20_000, 20_000),
                 r"treasury (?P<sign>loss|gain) of ₹ ?(?P<v>[\d,]+) crore"),
    "pbt_xt": ("Profit before tax excl. treasury", "INR cr", (100, 300_000),
               rf"Profit before tax excluding treasury {GROW} to {AMT}{ANY}compared to {PRIOR}"),
    "pbt": ("Profit before tax", "INR cr", (100, 300_000),
            rf"Profit before tax {GROW} year-on-year to {AMT}{ANY}from {PRIOR}"),
    "pat": ("Profit after tax", "INR cr", (100, 200_000),
            rf"Profit after tax {GROW} year-on-year to {AMT}{ANY}compared to {PRIOR}"),
    "advances": ("Total advances", "INR cr", (10_000, 50_000_000),
                 rf"Total advances {GROW} year-on-year{ANY}to {AMT}"),
    "deposits": ("Total deposits", "INR cr", (10_000, 50_000_000),
                 rf"Total period-end deposits {GROW} year-on-year{ANY}to {AMT}"),
    "casa": ("Average CASA ratio", "%", (10, 70),
             r"\(CASA\) ratio was (?P<v>[\d.]+)%"),
    "gnpa": ("Gross NPA ratio", "%", (0.0, 15.0),
             r"gross NPA ratio was (?P<v>[\d.]+)% at [A-Za-z]+ \d+, \d{4} compared to (?P<q>[\d.]+)%"),
    "nnpa": ("Net NPA ratio", "%", (0.0, 8.0),
             r"net NPA ratio was (?P<v>[\d.]+)% at [A-Za-z]+ \d+, \d{4} compared to (?P<q>[\d.]+)%"),
    "pcr": ("Provision coverage ratio", "%", (30, 100),
            r"provisioning coverage ratio on non-performing loans was (?P<v>[\d.]+)%"),
    "car": ("Total capital adequacy ratio", "%", (9, 30),
            r"total capital adequacy ratio (?:at [A-Za-z]+ \d+, \d{4} )?was (?P<v>[\d.]+)%"),
    "cet1": ("CET-1 ratio", "%", (5, 30),
             r"CET-1 ratio was (?P<v>[\d.]+)%"),
}

QUARTER_PATTERN = r"\((Q[1-4]-\d{4})\)"

# Accounting identities every release must satisfy (tolerance in INR crore for rounding).
IDENTITIES = [
    ("Core operating profit = NII + non-interest income - operating expenses",
     lambda m: m["nii"] + m["nonint"] - m["opex"], "cop", 2),
    ("PBT excl. treasury = core operating profit - provisions",
     lambda m: m["cop"] - m["provisions"], "pbt_xt", 2),
    ("PBT = PBT excl. treasury + treasury income",
     lambda m: m["pbt_xt"] + m["treasury"], "pbt", 2),
]
