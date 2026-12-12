"""Load validated quarterly figures into a copy of the ICICI Bank valuation model.

Adds a 'Quarterly' sheet (one column per quarter, blue = reported, comments hold the
source quote) and points the Valuation sheet's latest-quarter check at it. Only
PASS and REVIEW figures are written; REVIEW cells are shaded orange.
"""
import json
import os
import shutil
import subprocess

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .schema import METRICS

F = "Arial"
BLUE = Font(name=F, size=10, color="0000FF")
BLACK = Font(name=F, size=10)
BOLD = Font(name=F, size=10, bold=True)
HDR = Font(name=F, size=10, bold=True, color="FFFFFF")
HDR_FILL = PatternFill("solid", fgColor="1F3864")
REVIEW_FILL = PatternFill("solid", fgColor="FCE4D6")
CR = '#,##0;(#,##0);"-"'
PCT2 = '0.00"%"'
PCTF = '0.00%;(0.00%);"-"'


def update(model_in: str, model_out: str, history: dict, statuses: dict, quotes: dict) -> dict:
    """history: {quarter: {metric: value}}; statuses/quotes: {(quarter, metric): ...}."""
    shutil.copyfile(model_in, model_out)
    wb = load_workbook(model_out)
    if "Quarterly" in wb.sheetnames:
        del wb["Quarterly"]
    ws = wb.create_sheet("Quarterly", index=wb.sheetnames.index("Valuation") + 1)
    ws["A1"] = "Quarterly results (loaded by the earnings agent)"
    ws["A1"].font = Font(name=F, size=14, bold=True)
    ws["A2"] = ("Blue = figure taken from the bank's release; hover for the source quote. "
                "Orange fill = flagged for review. Black = formula.")
    ws["A2"].font = Font(name=F, size=10, italic=True, color="595959")

    quarters = list(history)
    ws.cell(4, 1, "Metric").font = HDR
    ws.cell(4, 1).fill = HDR_FILL
    for j, q in enumerate(quarters):
        c = ws.cell(4, 2 + j, q)
        c.font, c.fill = HDR, HDR_FILL
    row_of = {}
    for i, (key, (label, unit, _r, _p)) in enumerate(METRICS.items()):
        r = 5 + i
        row_of[key] = r
        ws.cell(r, 1, f"{label} ({'₹ crore' if unit == 'INR cr' else '%'})").font = BLACK
        for j, q in enumerate(quarters):
            v = history[q].get(key)
            if v is None:
                continue
            c = ws.cell(r, 2 + j, v)
            c.font = BLUE
            c.number_format = CR if unit == "INR cr" else PCT2
            quote = quotes.get((q, key))
            if quote:
                c.comment = Comment(f"Source: {quote[:300]}", "Earnings agent")
            if statuses.get((q, key)) == "REVIEW":
                c.fill = REVIEW_FILL

    r0 = 5 + len(METRICS) + 1
    ws.cell(r0, 1, "Checks and run-rates").font = BOLD
    calc = [
        ("Core operating profit check (should be 0)",
         lambda col: f"={col}{row_of['nii']}+{col}{row_of['nonint']}-{col}{row_of['opex']}-{col}{row_of['cop']}", CR),
        ("Annualised PAT (₹ crore)", lambda col: f"={col}{row_of['pat']}*4", CR),
        ("Annualised credit cost (provisions x 4 / period-end advances)",
         lambda col: f"=IFERROR({col}{row_of['provisions']}*4/{col}{row_of['advances']},0)", PCTF),
        ("Cost-to-income (opex / (NII + non-interest income))",
         lambda col: f"=IFERROR({col}{row_of['opex']}/({col}{row_of['nii']}+{col}{row_of['nonint']}),0)", PCTF),
    ]
    for i, (label, fn, fmt) in enumerate(calc):
        r = r0 + 1 + i
        ws.cell(r, 1, label).font = BLACK
        for j in range(len(quarters)):
            col = get_column_letter(2 + j)
            c = ws.cell(r, 2 + j, fn(col))
            c.font, c.number_format = BLACK, fmt
    cc_row = r0 + 3
    r = r0 + 1 + len(calc)
    ws.cell(r, 1, "FY27E credit cost assumed in the model").font = BLACK
    c = ws.cell(r, 2 + len(quarters) - 1, "=Assumptions!C11")
    c.font, c.number_format = Font(name=F, size=10, color="008000"), PCTF

    ws.column_dimensions["A"].width = 58
    for j in range(len(quarters)):
        ws.column_dimensions[get_column_letter(2 + j)].width = 14

    # Point the valuation sheet's latest-quarter check at the newest quarter
    latest_col = get_column_letter(1 + len(quarters))
    v = wb["Valuation"]
    v["A29"] = f"{quarters[-1]} reported PAT (₹ crore)"
    v["B29"] = f"=Quarterly!{latest_col}{row_of['pat']}"
    v["B29"].font = Font(name=F, size=10, color="008000")
    v["A31"] = f"Model quarterly run-rate vs {quarters[-1]} actual"
    wb.save(model_out)
    return {"latest_col": latest_col, "row_of": row_of, "credit_cost_row": cc_row}


def recalc(path: str) -> dict | None:
    """Recalculate with LibreOffice if a recalc script is configured; Excel recalculates on open anyway."""
    script = os.environ.get("BANKAGENT_RECALC")
    if not script or not os.path.exists(script):
        return None
    out = subprocess.run(["python3", script, path, "90"], capture_output=True, text=True)
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return {"error": out.stdout + out.stderr}


def read_outputs(path: str) -> dict:
    wb = load_workbook(path, data_only=True)
    v = wb["Valuation"]
    return {
        "value_per_share": v["B11"].value,
        "share_price": v["B12"].value,
        "upside": v["B13"].value,
        "fy27e_quarterly_pat": v["B30"].value,
        "runrate_gap": v["B31"].value,
        "fy27e_credit_cost": wb["Assumptions"]["C11"].value,
        "fy27e_nii_to_adv": wb["Assumptions"]["C8"].value,
    }
