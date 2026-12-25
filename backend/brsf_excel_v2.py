"""BRSF Star Reward V2 Excel workbook — policy-version aware export + import.

The reward month selected in the module decides the template: V1 months keep
the existing workbook in `brsf_excel.py`, V2 months (from 2026-10) use the
workbook built here. Everything derives from the existing V2 calculation
engine (`brsf_v2`, `brsf_v2_api`) and the existing manual-entry / override /
child-override layers — no business rule lives twice.
"""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

import brsf_v2 as v2
from brsf_validation import as_star_int

TEMPLATE_SCHEMA = "BRSF-V2-R2"
META_SHEET = "_BRSF_Metadata"
FIRST_DATA_ROW = 3

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]

# column, code, header, kind, rule
#   fixed     -> dropdown of the listed values
#   range     -> whole number between rule[0] and rule[1]
#   step      -> whole negative multiples of rule (per-incident penalties)
#   aggregate -> monthly raw total distributed across the effective weeks
V2_COLUMNS = [
    ("E", "P01", "Full Attendance\n(0 or +6)", "fixed", [0, 6]),
    ("F", "P03", "Innovation\n(0 to +10)", "range", (0, 10)),
    ("G", "P02", "Performance\nMonthly Effective Stars (0 to +15)", "aggregate", 3),
    ("H", "P04", "Learning\nMonthly Effective Stars (0 to +20)", "aggregate", 4),
    ("I", "P06", "Extra Effort\nSunday / Fixed Holiday (0 to +5)", "range", (0, 5)),
    ("J", "P05", "Research Engagement\nMonthly Raw Stars (3 per week)", "aggregate", 3),
    ("K", "P07", "Ownership\n(0 to +4)", "fixed", [0, 1, 2, 3, 4]),
    ("L", "N01", "N01 Invalid Leave /\nLate Notification (-1 each)", "step", 1),
    ("M", "N02", "N02 Emergency Leave\nProof Violation (-2 each)", "step", 2),
    ("N", "N03", "N03 Frequent\nEmergency Leave (0 or -3)", "fixed", [0, -3]),
    ("O", "N04", "N04 Short Research\nDuration (-1 per week)", "aggregate", -1),
    ("P", "N05", "N05 No Proof /\nVerification (-3 each)", "step", 3),
    ("Q", "N06", "N06 Frequent\nAbsences (0 or -3)", "fixed", [0, -3]),
    ("R", "N07", "N07 No Show /\nUnreachable (-3 each)", "step", 3),
    ("S", "N08", "N08 Unsafe\nConduct (-4 each)", "step", 4),
    ("T", "N09", "N09 Monthly Late\nArrivals (0 or -1)", "fixed", [0, -1]),
]
COL_BY_CODE = {code: col for col, code, *_ in V2_COLUMNS}
CODE_BY_COL = {col: code for col, code, *_ in V2_COLUMNS}
RULE_BY_CODE = {code: (kind, rule) for _c, code, _h, kind, rule in V2_COLUMNS}
AGGREGATE_CODES = ("P02", "P04", "P05", "N04")
PER_WEEK_MAX = {"P02": 3, "P04": 4, "P05": 3, "N04": -1}
# Learning and Performance monthly entries are already the final effective score, so
# their limit is the monthly maximum and never the per-week maximum times the weeks.
FIXED_AGGREGATE_MAX = {"P02": 15, "P04": 20}
CHILD_AGGREGATE_CODES = ("P05",)            # applied as weekly child overrides
RAW_AGGREGATE_CODES = ("P02", "P04")        # applied as an auditable monthly aggregate
OVERRIDE_AGGREGATE_CODES = ("N04",)         # applied as a parent override, evidence-limited
MANUAL_MONTHLY_CODES = ("P03", "P07")       # manual monthly criteria (manual_value)
NEGATIVE_CODES = ("N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09")

THIN = Side(style="thin", color="FF999999")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="FFF2F2F2")
TOTAL_FILL = PatternFill("solid", fgColor="FFEDF3FF")
LOCK = Protection(locked=True)
OPEN = Protection(locked=False)


def eff_col(col: str) -> str:
    """Protected helper column on the hidden sheet holding the effective value of `col`."""
    from openpyxl.utils import column_index_from_string
    return get_column_letter(column_index_from_string(col) + 1)


def eff_ref(col: str, row: int) -> str:
    return f"'{META_SHEET}'!{eff_col(col)}{row}"


def month_label(month: str) -> str:
    return f"{MONTH_NAMES[int(month[5:7]) - 1]} {month[:4]}"


def main_sheet_title(month: str) -> str:
    return f"BRSF {month_label(month)} V2"[:31]


def file_stem(month: str) -> str:
    return f"BRSF_Star_Reward_{month_label(month).replace(' ', '_')}_V2"


def fmt_date(iso) -> str:
    if not iso or len(str(iso)) < 10:
        return ""
    y, m, d = str(iso)[:10].split("-")
    return f"{d}-{m}-{y}"


def aggregate_bounds(code: str, W: int) -> tuple:
    """Monthly limit of an aggregate criterion for the given effective weeks."""
    if code in FIXED_AGGREGATE_MAX:
        return (0, FIXED_AGGREGATE_MAX[code])
    per = PER_WEEK_MAX[code]
    return (min(0, per * int(W)), max(0, per * int(W)))


def distribute(total: int, weeks: int) -> list:
    """Equal whole-star split; the remainder goes to the earliest weeks."""
    weeks = int(weeks)
    if weeks <= 0:
        return []
    m = abs(int(total))
    sign = -1 if int(total) < 0 else 1
    base, rem = divmod(m, weeks)
    return [sign * (base + (1 if i < rem else 0)) for i in range(weeks)]


def _sanitize(text) -> str:
    """Block spreadsheet formula injection in employee-controlled text."""
    s = "" if text is None else str(text)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def exported_values(result: dict, lines: dict) -> dict:
    """The effective editable values exported for one employee (the baseline)."""
    W = int(result.get("W") or 0)
    bd = result.get("breakdown") or {}
    agg = {}
    for code, payable_key in (("P02", "payable_performance"), ("P04", "payable_learning")):
        line = lines.get(code) or {}
        raw = line.get("excel_raw_stars")
        if raw is None:
            raw = int(bd.get(payable_key) or 0)
        agg[code] = min(int(raw), FIXED_AGGREGATE_MAX[code])
    ded = {d["code"]: int(d.get("value") or 0) for d in result.get("deductions") or []}
    return {
        "P01": int(result.get("attendance_star") or 0),
        "P03": int(result.get("innovation") or 0),
        "P02": agg["P02"],
        "P04": agg["P04"],
        "P06": min(int(result.get("extra_days") or 0), v2.EXTRA_EFFORT_CAP),
        "P05": int(result.get("R") or 0),
        "P07": int(result.get("ownership") or 0),
        **{code: ded.get(code, 0) for code in NEGATIVE_CODES},
        "_W": W,
    }


# --------------------------------------------------------------- workbook
def _policy_sheet(wb: Workbook, month: str, W: int) -> None:
    ws = wb.create_sheet("Policy")
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 74
    for col in ("E", "F", "H", "I", "J", "K"):
        ws.column_dimensions[col].width = 16
    ws.column_dimensions["J"].width = 30

    rows = [
        ("BluBridge Star Reward Policy", f"Version V2 — {month_label(month)}"),
        ("Effective policy period", f"From {month_label(v2.V2_FIRST_MONTH)} until the next approved version"),
        ("Effective assessment weeks", f"{W} effective week(s) for {month_label(month)}"),
        ("Employee eligibility", "Confirmed, Full-Time, Research Unit employees eligible for the reward month"),
        ("P01 Full Attendance", "All applicable working days present → +6, otherwise 0"),
        ("P02 Performance", "+3 per qualifying week automatically; the monthly figure entered by an "
                            "authorized Admin is already the final effective score (0 to 15) and is "
                            "never normalized again"),
        ("P03 Innovation", "Verified innovation value 0 to 10 for the month; it counts one-for-one "
                           "in Individual and Team Recognition"),
        ("P04 Learning", "+4 per qualifying week automatically; the monthly figure entered by an "
                         "authorized Admin is already the final effective score (0 to 20) and is "
                         "never normalized again"),
        ("P05 Research Engagement — weekly tiers",
         "Below 10:00 = 0 · 10:00 to below 10:30 = +1 · 10:30 to below 11:00 = +2 · 11:00 and above = +3"),
        ("P05 Research Engagement — monthly",
         f"Monthly raw maximum {3 * W}; normalized raw = ROUNDDOWN(raw × 5 / {W}, 0) capped at 15; "
         "converted payable maximum 10"),
        ("P06 Extra Effort", "Verified Sunday / management-declared fixed holiday working dates; payable cap +5"),
        ("P07 Ownership", "Monthly manual value 0, 1, 2, 3 or 4"),
        ("Attendance Group maximum", "21 = MIN(21, Full Attendance + Extra Effort + Converted Research)"),
        ("Learning Group maximum", "49 = MIN(49, Innovation + Ownership + Payable Performance + Payable Learning)"),
        ("Maximum positive stars", "70"),
        ("Four-week normalization",
         "Automatic weekly Learning and Performance normalize once as FLOOR(raw total × 5 / weeks); "
         "research normalizes once as FLOOR(raw × 5 / weeks) before the conversion table"),
        ("Five-week calculation", "Monthly raw totals are used without scaling"),
        ("Six-source-week combination",
         "A partial first and last review week are combined into one effective week → five effective weeks"),
        ("Monthly Excel aggregate allocation",
         "Enter the monthly total only. Weeks receive FLOOR(total / weeks) with the remainder assigned "
         "from the earliest effective week. The allocation never replaces verified evidence."),
        ("N01 Invalid Leave / Late Notification", "-1 per qualifying incident"),
        ("N02 Emergency Leave Proof Violation", "-2 per qualifying incident"),
        ("N03 Frequent Emergency Leave",
         "More than 2 qualifying Emergency Leave equivalent days (Full Day 1.0 / Half Day 0.5) → -3 once "
         "per month and one Unsafe Flag. Late arrivals do not contribute to N03."),
        ("N04 Short Research Duration", f"Weekly average below 09:30 → -1 per effective week (maximum -{W})"),
        ("N05 No Proof / Verification", "-3 per qualifying leave sequence without proof"),
        ("N06 Frequent Absences", "More than 4 absence-equivalent days → -3 once per month"),
        ("N07 No Show / Unreachable", "-3 per verified incident"),
        ("N08 Unsafe Conduct", "-4 per verified incident"),
        ("N09 Monthly Late Arrivals", "More than 3 qualifying late arrivals → -1 once per month"),
        ("Leave validity", "Leave validity and approval status are independent; only valid leave exempts"),
        ("Notification timing", "Sick / emergency before 09:00, late request before 09:30, reporting 10:30, "
                                "no-show identification 11:00"),
        ("Emergency / Sick Leave evidence", "Supporting proof is required for the leave sequence"),
        ("No Show verification", "HR-verified only; never created by an Excel upload"),
        ("Unsafe Flag", "N03, N06, N07 and N08 raise one flag per verified finding"),
        ("Recognition", "Recognition uses actual verified achievements plus the Innovation value "
                        "one-for-one; a monthly reporting allocation never counts as an achievement"),
        ("Award eligibility", "Existing recognition award approval workflow is unchanged"),
        ("Salary basis", "Effective-dated eligible gross salary for the reward month; maximum variable pay = 20%"),
        ("Two verified extra days", "Full payout needs 67+ stars AND 2 verified extra-effort dates"),
        ("Manual override restrictions",
         "Whole stars only, within the criterion limits; fixed criteria accept only their listed values"),
        ("Import instructions",
         "Edit only columns E to T in the main worksheet. Leave a cell blank to keep the current value. "
         "Upload the same workbook with the same reward month selected, review the preview and confirm."),
    ]
    ws["A1"] = "BluBridge Star Reward Policy"
    ws["A1"].font = Font(bold=True, size=14)
    r = 3
    for label, text in rows:
        ws.cell(row=r, column=1, value=label).font = Font(bold=True, size=10)
        c = ws.cell(row=r, column=2, value=text)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        r += 1

    # research conversion table (normalized raw -> payable) at E4:F20
    ws["E3"] = "Research conversion"
    ws["E3"].font = Font(bold=True)
    ws["E4"], ws["F4"] = "Normalized Raw", "Payable Research"
    for i in range(0, 16):
        ws.cell(row=5 + i, column=5, value=i)
        ws.cell(row=5 + i, column=6, value=v2.research_payable_from_normalized(i))
    # rating / payout table at H4:K13 (ascending for a range VLOOKUP)
    ws["H3"] = "Rating and payout"
    ws["H3"].font = Font(bold=True)
    ws["H4"], ws["I4"], ws["J4"], ws["K4"] = "Minimum Stars", "Rating", "Reward Level", "Payout (k of 11)"
    table = sorted(v2.RATING_TABLE, key=lambda t: t[0])
    for i, (minimum, rating, level, k) in enumerate(table):
        ws.cell(row=5 + i, column=8, value=minimum)
        ws.cell(row=5 + i, column=9, value=rating)
        ws.cell(row=5 + i, column=10, value=level)
        ws.cell(row=5 + i, column=11, value=k)
    for row in ws.iter_rows():
        for c in row:
            c.protection = LOCK
    ws.protection.sheet = True
    ws.protection.enable()


def _main_sheet(wb: Workbook, month: str, W: int, rows: list) -> None:
    ws = wb.active
    ws.title = main_sheet_title(month)
    ws["A1"] = f"BRSF {month_label(month)} V2 — {W} effective week(s)"
    ws.merge_cells("A1:D1")
    ws["E1"] = "Positive Stars"
    ws.merge_cells("E1:K1")
    ws["L1"] = "Negative Stars"
    ws.merge_cells("L1:T1")
    ws["U1"] = "Calculated Totals (protected)"
    ws.merge_cells("U1:Z1")
    for col, label in (("A", "Employee Name"), ("B", "Team Name"), ("C", "Date Of Joining"),
                       ("D", "Date Of Employee Confirmation")):
        ws[f"{col}2"] = label
    for col, _code, header, _k, _r in V2_COLUMNS:
        ws[f"{col}2"] = header
    for col, label in (("U", "Total Positive Stars"), ("V", "Total Negative Stars"),
                       ("W", "Total Stars"), ("X", "Payable Performance Stars"),
                       ("Y", "Payable Learning Stars"), ("Z", "Converted Payable Research Stars")):
        ws[f"{col}2"] = label

    for row in (1, 2):
        for col in range(1, 27):
            c = ws.cell(row=row, column=col)
            c.font = Font(bold=True, size=10)
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = BORDER
            c.fill = HEAD_FILL
            c.protection = LOCK
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 70
    widths = {"A": 22, "B": 18, "C": 14, "D": 18}
    for col in range(1, 27):
        letter = get_column_letter(col)
        ws.column_dimensions[letter].width = widths.get(letter, 15)
    ws.freeze_panes = "E3"

    conv = "Policy!$E$5:$F$20"
    for i, r in enumerate(rows):
        row = FIRST_DATA_ROW + i
        emp = r["employee"]
        for col, value in ((1, emp.get("full_name")), (2, emp.get("team") or ""),
                           (3, fmt_date(emp.get("date_of_joining"))),
                           (4, fmt_date(emp.get("confirmation_date")))):
            c = ws.cell(row=row, column=col, value=_sanitize(value))
            c.alignment = Alignment(vertical="center", wrap_text=True)
            c.protection = LOCK
        for col, code, _h, _k, _rule in V2_COLUMNS:
            c = ws[f"{col}{row}"]
            c.value = int(r["values"].get(code, 0))
            c.alignment = Alignment(horizontal="center")
            c.protection = OPEN
        ws[f"X{row}"] = f"={eff_ref('G', row)}"
        ws[f"Y{row}"] = f"={eff_ref('H', row)}"
        ws[f"Z{row}"] = (f"=VLOOKUP(MIN(15,ROUNDDOWN({eff_ref('J', row)}*5/{W},0)),"
                         f"{conv},2,FALSE)")
        ws[f"U{row}"] = (f"=MIN({v2.ATTENDANCE_GROUP_MAX},{eff_ref('E', row)}+"
                         f"{eff_ref('I', row)}+Z{row})"
                         f"+MIN({v2.LEARNING_GROUP_MAX},{eff_ref('F', row)}+"
                         f"{eff_ref('K', row)}+X{row}+Y{row})")
        ws[f"V{row}"] = f"=SUM('{META_SHEET}'!{eff_col('L')}{row}:{eff_col('T')}{row})"
        ws[f"W{row}"] = f"=U{row}+V{row}"
        for col in range(1, 27):
            c = ws.cell(row=row, column=col)
            c.border = BORDER
            if col >= 21:
                c.fill = TOTAL_FILL
                c.font = Font(bold=True)
                c.alignment = Alignment(horizontal="center")
                c.protection = LOCK
        ws.row_dimensions[row].height = 28

    last = FIRST_DATA_ROW + max(len(rows), 1) - 1
    for col, code, _h, kind, rule in V2_COLUMNS:
        if kind == "fixed":
            dv = DataValidation(type="list", formula1='"' + ",".join(str(v) for v in rule) + '"',
                                allow_blank=True, showErrorMessage=True,
                                errorTitle="Invalid star value",
                                error=f"{code} accepts only: {', '.join(str(v) for v in rule)}.")
        elif kind == "range":
            dv = DataValidation(type="whole", operator="between", formula1=str(rule[0]),
                                formula2=str(rule[1]), allow_blank=True, showErrorMessage=True,
                                errorTitle="Invalid star value",
                                error=f"{code} accepts whole numbers {rule[0]} to {rule[1]}.")
        elif kind == "aggregate":
            lo, hi = aggregate_bounds(code, W)
            dv = DataValidation(type="whole", operator="between", formula1=str(lo), formula2=str(hi),
                                allow_blank=True, showErrorMessage=True,
                                errorTitle="Invalid monthly total",
                                error=f"{code} monthly stars must be a whole number "
                                      f"between {lo} and {hi}.")
        else:   # step: negative whole multiples
            dv = DataValidation(type="custom",
                                formula1=f"=AND({col}{FIRST_DATA_ROW}<=0,"
                                         f"MOD({col}{FIRST_DATA_ROW},{rule})=0)",
                                allow_blank=True, showErrorMessage=True,
                                errorTitle="Invalid star value",
                                error=f"{code} accepts 0 or negative whole multiples of {rule}.")
        ws.add_data_validation(dv)
        dv.add(f"{col}{FIRST_DATA_ROW}:{col}{last}")

    ws.protection.sheet = True
    ws.protection.enable()


def _weekly_split_sheet(wb: Workbook, month: str, W: int, rows: list, week_labels: list) -> None:
    ws = wb.create_sheet("Weekly split")
    main = f"'{main_sheet_title(month)}'"
    head = ["Employee Name", "Weekly Criterion", "Monthly Input",
            *[f"Week {i + 1}\n{week_labels[i]}" for i in range(W)],
            "Distributed Total", "Adjusted / Normalized Raw", "Converted Payable Stars"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, size=10)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    ws.row_dimensions[1].height = 46
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 24
    for i in range(3, 4 + W + 3):
        ws.column_dimensions[get_column_letter(i)].width = 17

    criteria = [("P02", "Performance", "={m}", "effective"),
                ("P04", "Learning", "={m}", "effective"),
                ("P05", "Research Engagement", f"=MIN(15,ROUNDDOWN({{m}}*5/{W},0))", "research"),
                ("N04", "Short Research Duration", None, None)]
    r = 2
    for i, row in enumerate(rows):
        main_row = FIRST_DATA_ROW + i
        for code, label, norm, kind in criteria:
            col = COL_BY_CODE[code]
            m = eff_ref(col, main_row)
            ws.cell(row=r, column=1, value=_sanitize(row["employee"].get("full_name")))
            ws.cell(row=r, column=2, value=f"{code} {label}")
            ws.cell(row=r, column=3, value=f"={m}")
            originals = (row.get("weekly_original") or {}).get(code) or []
            exported = int(row["values"].get(code, 0) or 0)
            for w in range(1, W + 1):
                alloc = f"SIGN({m})*(INT(ABS({m})/{W})+IF(MOD(ABS({m}),{W})>={w},1,0))"
                if len(originals) >= w:
                    # unchanged or restored monthly value -> the ACTUAL original week
                    formula = f"=IF({m}={exported},{int(originals[w - 1])},{alloc})"
                else:
                    formula = f"={alloc}"
                ws.cell(row=r, column=3 + w, value=formula)
            first = get_column_letter(4)
            lastc = get_column_letter(3 + W)
            ws.cell(row=r, column=4 + W, value=f"=SUM({first}{r}:{lastc}{r})")
            if norm:
                ws.cell(row=r, column=5 + W, value=norm.format(m=m))
                if kind == "research":
                    ws.cell(row=r, column=6 + W,
                            value=f"=VLOOKUP({get_column_letter(5 + W)}{r},Policy!$E$5:$F$20,2,FALSE)")
                else:
                    ws.cell(row=r, column=6 + W, value=f"={get_column_letter(5 + W)}{r}")
            else:
                ws.cell(row=r, column=5 + W, value=f"={m}")
                ws.cell(row=r, column=6 + W, value=f"={m}")
            for c in range(1, 7 + W):
                cell = ws.cell(row=r, column=c)
                cell.border = BORDER
                cell.protection = LOCK
                if c >= 3:
                    cell.alignment = Alignment(horizontal="center")
            r += 1
    note = ("Equal whole-star distribution is the proposed aggregate allocation for a changed monthly "
            "total. It does not replace verified weekly evidence; unchanged monthly totals keep their "
            "original weekly records.")
    ws.cell(row=r + 1, column=1, value=note).font = Font(italic=True, size=9)
    ws.protection.sheet = True
    ws.protection.enable()


def _checks_sheet(wb: Workbook, rows: list) -> None:
    ws = wb.create_sheet("Monthly checks")
    head = ["Employee Name", "Qualifying Emergency Leave Equivalent Days", "N03 System Reference",
            "N03 Unsafe Flag Reference", "Qualifying Late Arrivals", "N09 System Reference",
            "Verified Extra Effort Dates", "Two Extra Days Requirement",
            "Verified Learning Achievement Weeks", "Verified Performance Achievement Weeks",
            "Verified Research Achievement Weeks", "Raw Research Excess",
            "Individual Recognition (projected)",
            "Team Recognition Points (projected)",
            "Team Average (projected)", "Review Status"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, size=10)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    ws.row_dimensions[1].height = 60
    ws.column_dimensions["A"].width = 22
    for i in range(2, len(head) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 16
    for i, r in enumerate(rows):
        res = r["result"]
        rec = res.get("recognition") or {}
        em = r["emergency_equivalent"]
        late_raw = res.get("late_dates")
        late = late_raw if isinstance(late_raw, int) else len(late_raw or [])
        ws.append([
            _sanitize(r["employee"].get("full_name")), em,
            -3 if em > 2 else 0, 1 if em > 2 else 0, late, -1 if late > 3 else 0,
            int(res.get("extra_days") or 0),
            "Met" if int(res.get("extra_days") or 0) >= 2 else "Not met",
            int(res.get("learning_weeks") or 0), int(res.get("performance_weeks") or 0),
            int(rec.get("recognition_research_weeks") or 0),
            max(0, int(res.get("R") or 0) - 10),
            None, None, None,
            "; ".join(res.get("review_flags") or []) or "OK",
        ])
        data_row = FIRST_DATA_ROW + i
        delta = f"'{META_SHEET}'!W{data_row}"
        ws.cell(row=i + 2, column=13,
                value=f"={int(rec.get('individual_recognition') or 0)}+{delta}")
        ws.cell(row=i + 2, column=14,
                value=f"={int(rec.get('team_contribution') or 0)}+{delta}")
        count = int(r.get("team_count") or 0)
        if count:
            team_range = (f"'{META_SHEET}'!$X${FIRST_DATA_ROW}:$X${FIRST_DATA_ROW + len(rows) - 1}")
            delta_range = (f"'{META_SHEET}'!$W${FIRST_DATA_ROW}:$W${FIRST_DATA_ROW + len(rows) - 1}")
            ws.cell(row=i + 2, column=15,
                    value=f"=ROUND(({int(r.get('team_total') or 0)}"
                          f"+SUMIF({team_range},'{META_SHEET}'!$X${data_row},{delta_range}))"
                          f"/{count},2)")
        else:
            ws.cell(row=i + 2, column=15, value="HRMS recalculation required")
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.border = BORDER
            c.protection = LOCK
            if c.column > 1:
                c.alignment = Alignment(horizontal="center", wrap_text=True)
    ws.protection.sheet = True
    ws.protection.enable()


def _variable_pay_sheet(wb: Workbook, month: str, rows: list) -> None:
    ws = wb.create_sheet("Variable pay")
    main = f"'{main_sheet_title(month)}'"
    head = ["Employee Name", "Full-Month Gross Salary", "Eligible Employment Days", "Eligible Gross Salary",
            "Maximum Variable Pay", "Final Stars", "Verified Extra Effort Days", "Payout Band",
            "Rating", "Reward Level", "Payout Rate (k/11)", "Final Reward Amount",
            "Learning Allocation (70%)", "Attendance Allocation (30%)", "Status"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, size=10)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    ws.row_dimensions[1].height = 56
    ws.column_dimensions["A"].width = 22
    for i in range(2, len(head) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 17

    rt = "Policy!$H$5:$K$13"
    for i, r in enumerate(rows):
        res = r["result"]
        money = res.get("money") or {}
        main_row = FIRST_DATA_ROW + i
        row = 2 + i
        stars = f"{main}!W{main_row}"
        ws.cell(row=row, column=1, value=_sanitize(r["employee"].get("full_name")))
        ws.cell(row=row, column=2, value=money.get("eligible_gross"))
        ws.cell(row=row, column=3, value=r.get("eligible_days"))
        ws.cell(row=row, column=4, value=money.get("applicable_basis"))
        ws.cell(row=row, column=5, value=money.get("cap"))
        ws.cell(row=row, column=6, value=f"={stars}")
        ws.cell(row=row, column=7, value=int(res.get("extra_days") or 0))
        gate = (f"AND({stars}>={v2.FULL_PAYOUT_MIN_SCORE},"
                f"G{row}<{v2.FULL_PAYOUT_MIN_EXTRA_DAYS})")
        ws.cell(row=row, column=8, value=f"=IF({stars}<0,\"Disciplinary Review\","
                                         f"IF({gate},\"Research Champion – Advanced\","
                                         f"VLOOKUP({stars},{rt},3,TRUE)))")
        ws.cell(row=row, column=9, value=f"=IF({stars}<0,0,IF(AND({stars}>={v2.FULL_PAYOUT_MIN_SCORE},"
                                        f"G{row}<{v2.FULL_PAYOUT_MIN_EXTRA_DAYS}),6,"
                                        f"VLOOKUP({stars},{rt},2,TRUE)))")
        ws.cell(row=row, column=10, value=f"=IF({stars}<0,\"Disciplinary Review\","
                                          f"IF(AND({stars}>={v2.FULL_PAYOUT_MIN_SCORE},"
                                          f"G{row}<{v2.FULL_PAYOUT_MIN_EXTRA_DAYS}),"
                                          f"\"Research Champion – Advanced\",VLOOKUP({stars},{rt},3,TRUE)))")
        ws.cell(row=row, column=11, value=f"=IF({stars}<0,0,IF(AND({stars}>={v2.FULL_PAYOUT_MIN_SCORE},"
                                         f"G{row}<{v2.FULL_PAYOUT_MIN_EXTRA_DAYS}),10,"
                                         f"VLOOKUP({stars},{rt},4,TRUE)))")
        # money appears only when the salary and the payout rate are genuinely known:
        # a missing salary stays blank and is never shown as zero
        ws.cell(row=row, column=12,
                value=f"=IF(AND(ISNUMBER(E{row}),ISNUMBER(K{row})),"
                      f"ROUND(E{row}*K{row}/{v2.PAYOUT_DENOMINATOR},2),\"\")")
        ws.cell(row=row, column=13,
                value=f"=IF(ISNUMBER(L{row}),ROUND(L{row}*0.7,2),\"\")")
        ws.cell(row=row, column=14,
                value=f"=IF(ISNUMBER(L{row}),ROUND(L{row}-M{row},2),\"\")")
        ws.cell(row=row, column=15, value=money.get("configuration_status"))
        for c in range(1, len(head) + 1):
            cell = ws.cell(row=row, column=c)
            cell.border = BORDER
            cell.protection = LOCK
            if c > 1:
                cell.alignment = Alignment(horizontal="center")
            if c in (2, 4, 5, 12, 13, 14):
                cell.number_format = "#,##0.00"
    ws.protection.sheet = True
    ws.protection.enable()


def _meta_sheet(wb: Workbook, month: str, W: int, rows: list, batch: dict) -> None:
    meta = wb.create_sheet(META_SHEET)
    meta["A1"] = "Key"
    meta["B1"] = "Value"
    info = [("BRSF Month", month), ("Reward Year", month[:4]), ("Reward Month Number", month[5:7]),
            ("Policy Version", "V2"), ("Template Schema Version", TEMPLATE_SCHEMA),
            ("Original Source Weeks", batch["source_weeks"]), ("Effective Week Count", W),
            ("Export Batch ID", batch["id"]), ("Export Timestamp", batch["created_at"]),
            ("Exported By", batch.get("created_by_name") or ""),
            ("Finalized", "Yes" if batch.get("finalized") else "No")]
    for i, (k, v) in enumerate(info, start=2):
        meta.cell(row=i, column=1, value=k)
        meta.cell(row=i, column=2, value=str(v))
    main = f"'{main_sheet_title(month)}'"
    meta.cell(row=1, column=6, value="Protected effective values (a cleared cell keeps its "
                                     "exported original; an explicit 0 is a real input)")
    for i, r in enumerate(rows):
        data_row = FIRST_DATA_ROW + i
        for col, code, *_ in V2_COLUMNS:
            original = int(r["values"].get(code, 0))
            meta[f"{eff_col(col)}{data_row}"] = (
                f"=IF(ISBLANK({main}!{col}{data_row}),{original},{main}!{col}{data_row})")
        # projected recognition delta: only Innovation and the deductions can change
        # recognition from a workbook edit — verified achievements never do
        orig_inn = int(r["values"].get("P03", 0))
        orig_ded = sum(int(r["values"].get(c, 0) or 0)
                       for c in ("N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09"))
        meta[f"W{data_row}"] = (f"=({eff_col('F')}{data_row}-{orig_inn})"
                                f"+(SUM({eff_col('L')}{data_row}:{eff_col('T')}{data_row})"
                                f"-({orig_ded}))")
        meta[f"X{data_row}"] = _sanitize(r["employee"].get("team") or "")
    meta.cell(row=1, column=23, value="Projected recognition change")
    meta.cell(row=1, column=24, value="Team key")
    start = len(info) + 4
    meta.cell(row=start - 1, column=1, value="Sheet Row")
    meta.cell(row=start - 1, column=2, value="Employee ID")
    meta.cell(row=start - 1, column=3, value="Employee Email")
    meta.cell(row=start - 1, column=4, value="Effective Week References")
    for i, r in enumerate(rows):
        meta.cell(row=start + i, column=1, value=FIRST_DATA_ROW + i)
        meta.cell(row=start + i, column=2, value=r["employee"]["id"])
        meta.cell(row=start + i, column=3, value=r["employee"].get("official_email") or "")
        meta.cell(row=start + i, column=4, value="; ".join(batch["week_labels"]))
    for row in meta.iter_rows():
        for c in row:
            c.protection = LOCK
    meta.sheet_state = "hidden"
    meta.protection.sheet = True
    meta.protection.enable()


def build_workbook(month: str, W: int, rows: list, batch: dict,
                   include_money: bool = True) -> io.BytesIO:
    wb = Workbook()
    _main_sheet(wb, month, W, rows)
    _weekly_split_sheet(wb, month, W, rows, batch["week_labels"])
    if include_money:
        _variable_pay_sheet(wb, month, rows)
    _checks_sheet(wb, rows)
    _policy_sheet(wb, month, W)
    _meta_sheet(wb, month, W, rows, batch)
    wb.security.lockStructure = True          # no renaming / moving / unhiding of sheets
    wb.calculation.fullCalcOnLoad = True
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ----------------------------------------------------------------- import
def read_workbook(content: bytes) -> dict:
    """Parse a V2 workbook: hidden metadata + the editable main-sheet cells."""
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception:
        raise HTTPException(status_code=400,
                            detail="The file could not be read. Upload the .xlsx workbook exported "
                                   "from this module (password-protected files are not supported).")
    if META_SHEET not in wb.sheetnames:
        raise HTTPException(status_code=400,
                            detail="This workbook has no BRSF metadata. Download the current workbook "
                                   "from this module and upload that file.")
    meta = wb[META_SHEET]
    info, emp_rows = {}, {}
    for r in meta.iter_rows(min_row=1, values_only=True):
        if not r or r[0] is None:
            continue
        key = str(r[0]).strip()
        if key == "Sheet Row":
            continue
        if key.isdigit():
            emp_rows[int(key)] = {"employee_id": r[1], "email": r[2]}
        else:
            info[key] = r[1]
    title = next((s for s in wb.sheetnames if s.startswith("BRSF ")), wb.sheetnames[0])
    ws = wb[title]
    raw_wb = load_workbook(io.BytesIO(content), data_only=False)
    raw_ws = raw_wb[title]
    cells = {}
    for row in range(FIRST_DATA_ROW, (ws.max_row or FIRST_DATA_ROW) + 1):
        values = {code: ws[f"{col}{row}"].value for col, code, *_ in V2_COLUMNS}
        formulas = {code: raw_ws[f"{col}{row}"].value for col, code, *_ in V2_COLUMNS}
        if all(v is None for v in values.values()) and not ws[f"A{row}"].value:
            continue
        cells[row] = {
            "name": str(ws[f"A{row}"].value or "").strip(),
            "values": values,
            "formula_codes": [code for code, v in formulas.items()
                              if isinstance(v, str) and v.startswith("=")],
        }
    return {"info": info, "employee_rows": emp_rows, "rows": cells, "sheet": title}


def parse_value(code: str, raw):
    """Blank -> None (keep current value). Everything else must be a whole star."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, str) and raw.strip().startswith("="):
        raise HTTPException(status_code=400,
                            detail=f"{code}: formulas are not accepted in a star input cell")
    return as_star_int(raw, f"{code} star value")


def check_limits(code: str, value: int, W: int) -> None:
    kind, rule = RULE_BY_CODE[code]
    if kind == "fixed":
        if value not in rule:
            raise HTTPException(status_code=400,
                                detail=f"{code} accepts only {', '.join(str(v) for v in rule)}.")
    elif kind == "range":
        if not (rule[0] <= value <= rule[1]):
            raise HTTPException(status_code=400,
                                detail=f"{code} must be between {rule[0]} and {rule[1]}.")
    elif kind == "aggregate":
        lo, hi = aggregate_bounds(code, W)
        if not (lo <= value <= hi):
            raise HTTPException(
                status_code=400,
                detail=f"{code} monthly stars must be between {lo} and {hi}"
                       + (f" for {W} effective week(s)." if code not in FIXED_AGGREGATE_MAX else "."))
    else:
        if value > 0 or value % rule:
            raise HTTPException(status_code=400,
                                detail=f"{code} accepts 0 or negative whole multiples of {rule}.")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())
