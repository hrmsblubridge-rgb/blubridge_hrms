"""Employee-facing Star Reward presentation (read-only).

Every value comes from the existing V1/V2 engines — nothing is recalculated
here and nothing is ever written. Salary, variable pay, monetary impact,
internal remarks, override history and other employees' data never enter a
response: the safe payload is assembled field by field.
"""
from calendar import monthrange
from datetime import date
from typing import Optional

from fastapi import Depends, HTTPException

from server import api_router, db, get_current_user, get_ist_now
from brsf_stars import (
    MONTH_LABELS, _minutes_to_hhmm, _month_bounds, _month_is_completed, _parse_iso,
    _resolve_final, criteria_for_month, eligible_employees, month_lock,
)
import brsf_v2 as v2
from brsf_v2_api import compute_v2

POLICY_START = "2025-01"            # earliest reward month the programme supports

# Employee-facing rule text per criterion (V2). V1 months fall back to the
# criterion name and a neutral rule line.
RULES_V2 = {
    "P01": "6 stars for attending all required working days",
    "P02": "Up to 3 stars per review week",
    "P03": "Up to 10 stars for monthly contributions",
    "P04": "Up to 4 stars per review week",
    "P05": "3 weekly stars for an average of 11h or more",
    "P06": "1 star per qualifying Sunday or fixed holiday",
    "P07": "Up to 4 stars in the monthly review",
    "N01": "1 star is deducted for each invalid leave request",
    "N02": "2 stars are deducted for each emergency leave notice violation",
    "N03": "3 stars are deducted when qualifying emergency leave exceeds two equivalent days",
    "N04": "1 star is deducted for each week below the 9h 30m research average",
    "N05": "3 stars are deducted when the required proof is not provided",
    "N06": "3 stars are deducted for frequent absences in a month",
    "N07": "3 stars are deducted for each verified no show",
    "N08": "4 stars are deducted for each verified unsafe conduct finding",
    "N09": "1 star is deducted for more than 3 qualifying late arrivals",
}


# Employee-facing category names for V2 (the stored criterion names stay
# untouched for Admin, V1 and every existing export).
CATEGORY_V2 = {
    "P01": "Full attendance", "P02": "Performance", "P03": "Innovation", "P04": "Learning",
    "P05": "Research engagement", "P06": "Extra effort", "P07": "Ownership",
    "N01": "Invalid leave request", "N02": "Emergency leave violation",
    "N03": "Frequent emergency leave", "N04": "Short research duration",
    "N05": "No proof or verification", "N06": "Frequent absences",
    "N07": "No show or unreachable", "N08": "Unsafe conduct", "N09": "Late arrivals",
}


# Employee-facing policy reference, resolved from the selected reward month.
V2_POSITIVE_RULES = [
    ("Full attendance on all required working days", "+6", "Monthly"),
    ("Performance assessment", "0 to +3", "Weekly"),
    ("Innovation assessment", "0 to +10", "Monthly"),
    ("Learning assessment", "0 to +4", "Weekly"),
    ("Research engagement \u2022 Average of 10h to under 10h 30m", "+1", "Weekly"),
    ("Research engagement \u2022 Average of 10h 30m to under 11h", "+2", "Weekly"),
    ("Research engagement \u2022 Average of at least 11h", "+3", "Weekly"),
    ("Extra effort on a qualifying Sunday or fixed holiday", "+1", "Per qualifying day"),
    ("Ownership assessment", "0 to +4", "Monthly"),
]
V2_NEGATIVE_RULES = [
    ("Invalid leave request", "\u22121", "Per instance"),
    ("Emergency leave violation", "\u22122", "Per instance"),
    ("Frequent emergency leave \u2022 More than 2 equivalent days", "\u22123", "Monthly"),
    ("Short research duration \u2022 Weekly average below 9h 30m", "\u22121", "Weekly"),
    ("Missing required proof or verification", "\u22123", "Per instance"),
    ("Frequent absences \u2022 More than 4 equivalent days", "\u22123", "Monthly"),
    ("No show or unreachable", "\u22123", "Per verified instance"),
    ("Unsafe conduct", "\u22124", "Per instance"),
    ("Late arrivals \u2022 More than 3 qualifying late arrivals", "\u22121", "Monthly"),
]
V2_POSITIVE_NOTE = ("Monthly limits after conversion or normalization include 15 for performance, "
                    "20 for learning, 10 for research and 5 for extra effort. Paid leave and "
                    "half-day leave disqualify full attendance. A Sunday and a fixed holiday on "
                    "the same date count once.")
V2_NEGATIVE_NOTE = ("A full day of emergency leave counts as 1 equivalent day and a half day as "
                    "0.5. Late arrivals are counted separately from emergency leave. The short "
                    "research deduction applies per effective review week.")
PERIOD_BY_FREQUENCY = {"weekly": "Weekly", "monthly": "Monthly", "instance": "Per instance"}


def _rules_for(month: str, version: str, weeks: Optional[int]) -> dict:
    """Policy reference for the selected month — never the employee's own result."""
    if version == "V2":
        positive = [{"rule": r, "stars": c, "period": p} for r, c, p in V2_POSITIVE_RULES]
        negative = [{"rule": r, "stars": c, "period": p} for r, c, p in V2_NEGATIVE_RULES]
        positive_note, negative_note = V2_POSITIVE_NOTE, V2_NEGATIVE_NOTE
        if weeks == 4:
            positive_note += (" This month has four review weeks, so weekly performance and "
                              "learning scores are normalized under the policy.")
        elif weeks == 5:
            positive_note += (" Where a month starts and ends with partial weeks, the first and "
                              "last are combined into one effective review week.")
    else:
        positive, negative = [], []
        for code, name, sign, _ctype, freq, cap in criteria_for_month(month):
            row = {"rule": name,
                   "stars": ("As applicable" if not cap
                             else f"0 to +{cap}" if sign > 0 and cap > 1
                             else f"+{cap}" if sign > 0
                             else f"\u2212{abs(cap)}"),
                   "period": PERIOD_BY_FREQUENCY.get(freq, "Monthly")}
            (positive if sign > 0 else negative).append(row)
        positive_note = negative_note = None
    return {"version": version, "positive": positive, "negative": negative,
            "positive_note": positive_note, "negative_note": negative_note}


def _label(month: str) -> str:
    return f"{MONTH_LABELS[int(month[5:7]) - 1]} {month[:4]}"


def _day_label(iso: Optional[str]) -> Optional[str]:
    """02 Nov — employee-friendly, never a raw ISO string."""
    d = _parse_iso(iso)
    return f"{d.day:02d} {MONTH_LABELS[d.month - 1][:3]}" if d else None


def _range_label(start: Optional[str], end: Optional[str]) -> Optional[str]:
    a, b = _day_label(start), _day_label(end)
    if not a:
        return None
    if not b or a == b:
        return a
    return f"{a[:2]} – {b}" if a[3:] == b[3:] else f"{a} – {b}"


def _shift(month: str, delta: int) -> str:
    y, m = int(month[:4]), int(month[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y}-{m:02d}"


def _previous_completed_month() -> str:
    now = get_ist_now()
    return _shift(f"{now.year}-{now.month:02d}", -1)


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + (int(b[5:7]) - int(a[5:7]))


async def _me(current_user: dict) -> dict:
    emp = await db.employees.find_one({"id": current_user.get("employee_id")}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee profile not found")
    return emp


def _validate_month(month: str):
    if not month or len(month) != 7 or month[4] != "-":
        raise HTTPException(status_code=400, detail="A reward month (YYYY-MM) is required")
    try:
        int(month[:4]), int(month[5:7])
    except ValueError:
        raise HTTPException(status_code=400, detail="A reward month (YYYY-MM) is required")
    if not 1 <= int(month[5:7]) <= 12:
        raise HTTPException(status_code=400, detail="A reward month (YYYY-MM) is required")
    if not _month_is_completed(month):
        raise HTTPException(status_code=400,
                            detail=f"{_label(month)} is not a completed month yet. "
                                   "Only completed months can be viewed.")


async def _stored_lines(emp: dict, month: str) -> dict:
    """Stored star lines only — a read never generates a transient calculation."""
    year, mon = int(month[:4]), int(month[5:7])
    out = {}
    async for l in db.brsf_star_lines.find(
            {"employee_id": emp["id"], "year": year, "month": mon}, {"_id": 0}):
        l["final_value"] = _resolve_final(l)
        out[l["code"]] = l
    return out


def _stars(value) -> int:
    return int(round(float(value or 0)))


def _week_range(weeks: list, number) -> Optional[dict]:
    for w in weeks:
        if w.get("week") == number:
            return w
    return None


def _attendance_detail(line: dict, start: str, end: str) -> dict:
    breaches = [{"date": _day_label(c.get("date")), "kind": c.get("kind")}
                for c in (line.get("children") or line.get("system_children") or [])
                if c.get("date")]
    return {"type": "attendance", "period": _range_label(start, end),
            "breaches": breaches}


def _weekly_detail(line: dict, weeks: list, per_week: int, raw_total,
                   payable) -> Optional[dict]:
    rows = []
    for w in (line.get("weekly") or []):
        rng = _week_range(weeks, w.get("week"))
        rows.append({"week": w.get("week"),
                     "dates": _range_label((rng or {}).get("start"), (rng or {}).get("end")),
                     "label": (rng or {}).get("label"),
                     "stars": _stars(w.get("value"))})
    if not rows:
        return None
    return {"type": "weekly", "per_week": per_week, "rows": rows,
            "raw_total": _stars(raw_total), "monthly_contribution": _stars(payable)}


def _research_detail(weekly: list, raw: int, payable: int, weeks: list) -> dict:
    rows = []
    for w in weekly:
        rng = _week_range(weeks, w.get("week")) or {}
        has_days = bool(w.get("eligible_days"))
        total = w.get("total_hhmm")
        if has_days and not total and w.get("avg_minutes") is not None:
            total = _minutes_to_hhmm(float(w["avg_minutes"]) * int(w["eligible_days"]))
        rows.append({"week": w.get("week"),
                     "dates": _range_label(w.get("start"), w.get("end")),
                     "label": rng.get("label"), "combined": bool(rng.get("combined")),
                     "eligible_days": w.get("eligible_days") if has_days else None,
                     "total_hhmm": total if has_days else None,
                     "average_hhmm": w.get("avg_hhmm") if has_days else None,
                     "stars": _stars(w.get("award")) if has_days else None})
    evidence = any(r["eligible_days"] for r in rows)
    return {"type": "research", "rows": rows, "raw_total": _stars(raw),
            "evidence": evidence, "monthly_contribution": _stars(payable)}


def _extra_detail(dates: list) -> dict:
    return {"type": "dates",
            "rows": [{"date": _day_label(d.get("date")), "kind": d.get("kind"),
                      "stars": _stars(d.get("value") if d.get("value") is not None else 1)}
                     for d in dates]}


def _emergency_detail(line: dict) -> dict:
    seen, rows, total = set(), [], 0.0
    for c in (line.get("system_children") or []):
        key = c.get("leave_id") or c.get("key")
        if key in seen:
            continue
        seen.add(key)
        rows.append({"date": _day_label(c.get("date")), "duration": c.get("split"),
                     "equivalent": c.get("equivalent")})
        total += float(c.get("equivalent") or 0)
    return {"type": "emergency", "rows": rows,
            "equivalent_total": (int(total) if float(total).is_integer() else round(total, 2)),
            "allowance": 2.0}


def _late_detail(line: dict) -> dict:
    rows = [{"date": _day_label(c.get("date")), "reporting_time": c.get("reporting_time"),
             "check_in": c.get("punch_in"), "counted": bool(c.get("counted")),
             "reason": c.get("reason")}
            for c in (line.get("system_children") or [])]
    return {"type": "late", "rows": rows,
            "counted": sum(1 for r in rows if r["counted"]), "allowance": 3}


def _shortfall_detail(line: dict, weeks: list) -> dict:
    rows = []
    for c in (line.get("system_children") or []):
        if not c.get("eligible_days"):
            continue
        rng = _week_range(weeks, c.get("week")) or {}
        rows.append({"week": c.get("week"),
                     "dates": _range_label(c.get("start"), c.get("end")),
                     "label": rng.get("label"), "eligible_days": c.get("eligible_days"),
                     "average_hhmm": c.get("avg_hhmm"),
                     "stars": _stars(c.get("value"))})
    return {"type": "weekly_shortfall", "rows": rows,
            "minimum_hhmm": _minutes_to_hhmm(v2.RESEARCH_SHORTFALL_MINUTES)}


def _reason_positive(code: str, stars: int, r: dict, month_label: str) -> str:
    W = r.get("W") or 0
    if code == "P01":
        return ("You attended every required working day."
                if stars else "You did not qualify for full attendance in this month.")
    if code == "P02":
        return (f"Your performance was assessed across {W} review week(s)."
                if stars else "No performance stars were awarded for this month.")
    if code == "P03":
        return (f"You received {stars} innovation star(s) in this month's assessment."
                if stars else "No innovation stars were awarded for this month.")
    if code == "P04":
        return (f"Your learning was assessed across {W} review week(s)."
                if stars else "No learning stars were awarded for this month.")
    if code == "P05":
        if stars:
            return (f"Your weekly research averages converted to {stars} monthly star(s).")
        return "No research engagement stars were awarded for this month."
    if code == "P06":
        if stars:
            return f"{stars} qualifying Sunday or fixed-holiday working day(s) were recorded."
        return "No qualifying Sunday or fixed-holiday work was recorded."
    if code == "P07":
        return (f"You received {stars} ownership star(s) in this month's assessment."
                if stars else "No ownership stars were awarded for this month.")
    return f"{stars} star(s) were awarded under this category for {month_label}."


def _reason_negative(code: str, stars: int, detail: Optional[dict], events: int) -> str:
    if stars == 0:
        if code == "N03" and detail:
            return (f"{detail['equivalent_total']} qualifying emergency leave day(s) were "
                    f"recorded. The deduction applies only above {detail['allowance']} days.")
        if code == "N09" and detail:
            return (f"{detail['counted']} qualifying late arrival(s) were recorded. The monthly "
                    f"allowance is {detail['allowance']}.")
        return "No stars were deducted under this category for the selected month."
    if code == "N03" and detail and detail["equivalent_total"] > detail["allowance"]:
        return (f"{detail['equivalent_total']} qualifying emergency leave day(s) were recorded, "
                f"above the {detail['allowance']} day allowance.")
    if code == "N09" and detail and detail["counted"] > detail["allowance"]:
        return (f"{detail['counted']} qualifying late arrival(s) were recorded. The monthly "
                f"allowance is {detail['allowance']}.")
    if code == "N04" and detail:
        return f"{len([r for r in detail['rows'] if r['stars']])} week(s) fell below the required research average."
    if events:
        return f"{events} qualifying record(s) were applied in this month's assessment."
    return "A deduction was applied in this month's assessment."


async def _approved_awards(emp_id: str, month: str) -> list:
    """Employee-visible recognition awards approved through the existing workflow."""
    try:
        from brsf_v2_awards import INDIVIDUAL_AWARDS
    except Exception:
        return []
    rows = await db.brsf_v2_awards.find(
        {"month": month, "subject_id": emp_id, "scope": "individual"}, {"_id": 0}).to_list(20)
    # A row in this collection means the award was approved through the existing
    # HR workflow. Only its name is returned — never its monetary value.
    return [{"title": (INDIVIDUAL_AWARDS.get(r.get("award_key")) or {}).get("name")
                      or str(r.get("award_key") or "").replace("_", " ").title()}
            for r in rows]


def _v2_rows(r: dict, lines: dict, month: str) -> list:
    b = r.get("breakdown") or {}
    weeks = r.get("weeks") or []
    start, end = (weeks[0].get("start") if weeks else None), (weeks[-1].get("end") if weeks else None)
    ded_by_code = {d["code"]: d for d in (r.get("deductions") or [])}
    value_map = {
        "P01": r.get("attendance_star"), "P02": b.get("payable_performance"),
        "P03": r.get("innovation"), "P04": b.get("payable_learning"),
        "P05": b.get("payable_research"), "P06": b.get("payable_extra_effort"),
        "P07": r.get("ownership"),
    }
    rows = []
    for code, name, sign, _ctype, _freq, cap in criteria_for_month(month):
        line = lines.get(code) or {}
        if sign > 0:
            stars = _stars(value_map.get(code))
            detail = None
            if code == "P01":
                detail = _attendance_detail(line, start, end)
            elif code == "P02":
                detail = _weekly_detail(line, weeks, 3, r.get("performance_weeks"), stars)
            elif code == "P04":
                detail = _weekly_detail(line, weeks, 4, r.get("learning_weeks"), stars)
            elif code == "P05":
                detail = _research_detail(r.get("research_weekly") or [], r.get("R"), stars, weeks)
            elif code == "P06":
                detail = _extra_detail(r.get("extra_effort_dates") or [])
            elif code in ("P03", "P07"):
                detail = {"type": "monthly", "maximum": cap, "stars": stars,
                          "assessment": ("A monthly assessment recorded this result."
                                         if stars else
                                         "No monthly assessment value was recorded.")}
            reason = _reason_positive(code, stars, r, _label(month))
        else:
            ded = ded_by_code.get(code) or {}
            stars = _stars(ded.get("value"))
            detail = None
            if code == "N03":
                detail = _emergency_detail(line)
            elif code == "N09":
                detail = _late_detail(line)
            elif code == "N04":
                detail = _shortfall_detail(line, weeks)
            reason = _reason_negative(code, stars, detail, int(ded.get("events") or 0))
        if detail and detail["type"] not in ("attendance", "monthly") \
                and not detail.get("rows"):
            detail = None
        rows.append({"code": code, "group": "positive" if sign > 0 else "negative",
                     "category": CATEGORY_V2.get(code, name),
                     "rule": RULES_V2.get(code, ""),
                     "reason": reason, "stars": stars, "detail": detail})
    return rows


def _v1_rows(lines: dict, month: str) -> list:
    rows = []
    for code, name, sign, _ctype, _freq, cap in criteria_for_month(month):
        line = lines.get(code) or {}
        stars = _stars(line.get("final_value"))
        rule = (f"Up to {cap} star(s) for this criterion" if cap
                else ("Stars are awarded under this criterion" if sign > 0
                      else "Stars are deducted under this criterion"))
        if sign > 0:
            reason = (f"You received {stars} star(s) under this category."
                      if stars else "No stars were awarded under this category.")
        else:
            reason = (f"{abs(stars)} star(s) were deducted under this category."
                      if stars else "No stars were deducted under this category.")
        rows.append({"code": code, "group": "positive" if sign > 0 else "negative",
                     "category": name, "rule": rule, "reason": reason,
                     "stars": stars, "detail": None})
    return rows


async def _monthly_payload(emp: dict, month: str, include_rows: bool = True) -> dict:
    version = v2.version_for_month(month)
    base = {"month": month, "month_label": _label(month), "version": version,
            "weeks": None, "status": "not_generated", "finalized": False,
            "provisional": False, "eligible": True, "generated": False,
            "positive": None, "negative": None, "total": None, "recognition": None,
            "award_level": None, "awards": [], "rows": [], "review_pending": False,
            "rules": None, "message": None}
    eligible = any(e["id"] == emp["id"] for e in await eligible_employees(month))
    if not eligible:
        base.update({"status": "ineligible", "eligible": False,
                     "message": f"You were not eligible for the Star Reward programme for "
                                f"{_label(month)}."})
        return base
    lines = await _stored_lines(emp, month)
    if not lines:
        base["message"] = (f"Star Rewards for {_label(month)} have not been generated yet. "
                           "Please check again later.")
        return base
    finalized = bool(await month_lock(month))
    base.update({"generated": True, "finalized": finalized, "provisional": not finalized,
                 "status": "finalized" if finalized else "awaiting_hr"})
    if version == "V2":
        r = await compute_v2(emp, month)
        rows = _v2_rows(r, lines, month) if include_rows else []
        b = r.get("breakdown") or {}
        # the authoritative positive total is the approved capped group sum
        positive = _stars(b.get("attendance_group")) + _stars(b.get("learning_group"))
        base.update({
            "weeks": r.get("W"),
            "positive": positive,
            "negative": _stars(r.get("deduction_total")),
            "total": _stars(r.get("score")),
            "recognition": (r.get("recognition") or {}).get("individual_recognition"),
            "award_level": r.get("level"),
            "rows": rows,
            # salary / monetary review notes are HR-only and never surface here
            "review_pending": any("salary" not in f.lower() and "monetary" not in f.lower()
                                  and "reward" not in f.lower()
                                  for f in (r.get("review_flags") or [])),
        })
    else:
        rows = _v1_rows(lines, month) if include_rows else []
        finals = [_stars(l.get("final_value")) for l in lines.values()]
        base.update({
            "positive": sum(v for v in finals if v > 0),
            "negative": sum(v for v in finals if v < 0),
            "rows": rows,
        })
        base["total"] = base["positive"] + base["negative"]
    base["awards"] = await _approved_awards(emp["id"], month)
    if include_rows:
        base["rules"] = _rules_for(month, version, base["weeks"])
    return base


# --------------------------------------------------------------------- routes
@api_router.get("/employee/star-rewards/months")
async def employee_reward_months(current_user: dict = Depends(get_current_user)):
    """Selectable reward months for the authenticated employee."""
    emp = await _me(current_user)
    last = _previous_completed_month()
    join = _parse_iso(emp.get("date_of_joining"))
    first = POLICY_START
    if join:
        first = max(first, f"{join.year}-{join.month:02d}")
    months = []
    cursor = last
    while _months_between(first, cursor) >= 0 and len(months) < 120:
        months.append({"month": cursor, "label": _label(cursor),
                       "version": v2.version_for_month(cursor)})
        cursor = _shift(cursor, -1)
    default_from = _shift(last, -2)
    if _months_between(first, default_from) < 0:
        default_from = first
    return {"months": months, "default_month": last if months else None,
            "comparison_default": ({"from_month": default_from, "to_month": last}
                                   if len(months) >= 2 else None),
            "comparison_available": len(months) >= 2}


@api_router.get("/employee/star-rewards/monthly")
async def employee_reward_monthly(month: str, current_user: dict = Depends(get_current_user)):
    """One reward month for the authenticated employee — finalized or provisional."""
    emp = await _me(current_user)
    _validate_month(month)
    payload = await _monthly_payload(emp, month)
    payload["employee"] = {"full_name": emp.get("full_name")}
    return payload


@api_router.get("/employee/star-rewards/comparison")
async def employee_reward_comparison(from_month: str, to_month: str,
                                     current_user: dict = Depends(get_current_user)):
    """Chronological month-wise results plus totals over every available result."""
    emp = await _me(current_user)
    _validate_month(from_month)
    _validate_month(to_month)
    if _months_between(from_month, to_month) == 0:
        raise HTTPException(status_code=400,
                            detail="Please select an end month later than the start month.")
    if _months_between(from_month, to_month) < 0:
        raise HTTPException(status_code=400,
                            detail="The end month must be later than the start month.")
    rows, cursor = [], from_month
    while _months_between(cursor, to_month) >= 0:
        payload = await _monthly_payload(emp, cursor, include_rows=False)
        rows.append({k: payload[k] for k in ("month", "month_label", "version", "status",
                                             "finalized", "provisional", "eligible",
                                             "generated", "positive", "negative", "total",
                                             "recognition", "award_level", "message")})
        cursor = _shift(cursor, 1)
    generated = [r for r in rows if r["generated"]]
    finalized = [r for r in generated if r["finalized"]]
    provisional = [r for r in generated if not r["finalized"]]
    missing = [r for r in rows if not r["generated"]]
    subtotals = {}
    for r in generated:
        s = subtotals.setdefault(r["version"], {"months": 0, "positive": 0, "negative": 0,
                                                "total": 0})
        s["months"] += 1
        s["positive"] += r["positive"] or 0
        s["negative"] += r["negative"] or 0
        s["total"] += r["total"] or 0
    return {
        "from_month": from_month, "to_month": to_month,
        "range_label": (f"{MONTH_LABELS[int(from_month[5:7]) - 1]} – {_label(to_month)}"
                        if from_month[:4] == to_month[:4]
                        else f"{_label(from_month)} – {_label(to_month)}"),
        "selected_months": len(rows), "finalized_months": len(finalized),
        # totals cover every available generated result, provisional ones included
        "included_months": len(generated),
        "not_generated_months": len(missing),
        "all_finalized": bool(generated) and not provisional,
        "total_positive": sum(r["positive"] or 0 for r in generated) if generated else None,
        "total_negative": sum(r["negative"] or 0 for r in generated) if generated else None,
        "total_stars": sum(r["total"] or 0 for r in generated) if generated else None,
        "policy_subtotals": [{"version": k, **vals} for k, vals in sorted(subtotals.items())],
        "provisional_months": [r["month_label"] for r in provisional],
        "not_generated_month_labels": [r["month_label"] for r in missing],
        "rows": rows,
    }


# ---------------------------------------------------------- reward level reference
def _pct(value: float) -> str:
    return f"{int(round(value))}%" if abs(value - round(value)) < 1e-9 else f"{value:.2f}%"


def _v2_levels() -> list:
    """Built from the authoritative V2 rating table — presentation only."""
    rows, table = [], v2.RATING_TABLE
    for i, (floor, rating, level, k) in enumerate(table):
        upper = table[i - 1][0] - 1 if i else None
        label = f"{floor} and above" if upper is None else (
            f"{floor}\u2013{upper}" if floor != upper else str(floor))
        share = k / v2.PAYOUT_DENOMINATOR
        rows.append({
            "stars": label, "rating": rating, "level": level,
            "payout": _pct(share * 100), "fraction": f"{k}/{v2.PAYOUT_DENOMINATOR}",
            "learning": _pct(share * 70), "attendance": _pct(share * 30),
            "highest": floor == v2.FULL_PAYOUT_MIN_SCORE,
        })
    return rows


def _v1_levels(include_cash: bool) -> list:
    """Built from the authoritative V1 reward bands — presentation only."""
    from brsf_overall import REWARD_BANDS, UNSAFE_BAND
    rows = []
    for i, (floor, category, cash, _action) in enumerate(REWARD_BANDS):
        upper = REWARD_BANDS[i - 1][0] - 1 if i else None
        label = f"{floor} and above" if upper is None else (
            f"{floor}\u2013{upper}" if floor != upper else str(floor))
        row = {"stars": label, "level": category}
        if include_cash:
            row["cash"] = cash
        rows.append(row)
    row = {"stars": "0 and below", "level": UNSAFE_BAND[0]}
    if include_cash:
        row["cash"] = UNSAFE_BAND[1]
    rows.append(row)
    return rows


PREMIER_NOTE = {
    "title": "Research Premier requires 67 or more stars and at least two verified extra workdays.",
    "detail": ("With fewer than two verified days, the highest possible level is "
               "Research Champion \u2013 Advanced (90.91% of the cap)."),
}


def _levels_payload(version: str, include_cash: bool) -> dict:
    if version == "V2":
        return {"version": "V2", "columns": 6, "levels": _v2_levels(),
                "note": PREMIER_NOTE, "effective_from": "October 2026",
                "explanation": ("Each percentage is a share of the full monthly reward cap. "
                                "Learning and attendance make up the total payout.")}
    if version == "V1":
        return {"version": "V1", "columns": 3 if include_cash else 2,
                "levels": _v1_levels(include_cash), "note": None, "effective_from": None,
                "explanation": ("Reward levels applied to monthly star totals up to "
                                "September 2026.")}
    return {"version": version, "columns": 0, "levels": [], "note": None,
            "effective_from": None,
            "explanation": "Reward level information is not available for this policy version."}


@api_router.get("/employee/star-rewards/reward-levels")
async def employee_reward_levels(month: str, current_user: dict = Depends(get_current_user)):
    """Generic, non-monetary reward level reference for the selected reward month."""
    await _me(current_user)
    _validate_month(month)
    payload = _levels_payload(v2.version_for_month(month), include_cash=False)
    payload.update({"month": month, "month_label": _label(month)})
    return payload


@api_router.get("/brsf/policy-reference")
async def brsf_policy_reference(from_month: str, to_month: str,
                                current_user: dict = Depends(get_current_user)):
    """Policy versions covering an applied Overall Star period (Admin / HR Admin)."""
    from brsf_stars import _require_star_admin
    _require_star_admin(current_user)
    for m in (from_month, to_month):
        if not m or len(m) != 7 or m[4] != "-":
            raise HTTPException(status_code=400, detail="A month range (YYYY-MM) is required")
    if _months_between(from_month, to_month) < 0:
        from_month, to_month = to_month, from_month
    spans, cursor = {}, from_month
    while _months_between(cursor, to_month) >= 0:
        ver = v2.version_for_month(cursor)
        span = spans.setdefault(ver, {"from_month": cursor, "to_month": cursor})
        span["to_month"] = cursor
        cursor = _shift(cursor, 1)
    versions = sorted(spans)
    return {
        "from_month": from_month, "to_month": to_month, "versions": versions,
        "default_version": versions[-1] if versions else None,
        "periods": {v: {"label": f"{_label(s['from_month'])} \u2013 {_label(s['to_month'])}"}
                    for v, s in spans.items()},
        "references": {v: _levels_payload(v, include_cash=True) for v in versions},
    }
