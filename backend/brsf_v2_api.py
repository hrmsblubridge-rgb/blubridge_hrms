"""BRSF V2 — Variable Pay: derives V2 results from the EXISTING V1 criteria engine.

Nothing in the V1 data model is rewritten. Stored achievements (system values,
manual entries, child overrides, deletions, finalization) stay the source of
truth; this module re-weights them with the V2 rules, normalizes once, scores,
and applies the salary cap. Read endpoints never mutate stored stars.
"""
import io
import uuid
from calendar import monthrange
from datetime import date, datetime
from typing import Optional

from fastapi import Body, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from server import api_router, db, get_current_user, get_ist_now
from brsf_stars import (
    CRITERIA, CRITERIA_MAP, _minutes_to_hhmm, _month_bounds, _parse_iso, _require_star_admin,
    _resolve_final, _week_buckets, compute_system_values, eligible_employees, month_lock,
)
import brsf_v2 as v2
import brsf_v2_leave as v2leave
from brsf_salary import applicable_salary

V2_FINDING_CODES = {"N01": "n01", "N02": "n02", "N05": "n05"}

DEDUCTION_CODES = ["N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09"]
FLAG_CODES = {"N03", "N06", "N07", "N08"}
OWNERSHIP_CODE = "P07"


def _month_key(month: str) -> tuple:
    return int(month[:4]), int(month[5:7])


async def _lines_for(emp: dict, month: str) -> dict:
    """Stored lines when they exist, otherwise a transient in-memory calculation
    (a read must never create or change star data)."""
    year, mon = _month_key(month)
    stored = {l["code"]: l async for l in db.brsf_star_lines.find(
        {"employee_id": emp["id"], "year": year, "month": mon}, {"_id": 0})}
    if stored:
        for l in stored.values():
            l["final_value"] = _resolve_final(l)
        return stored
    system = await compute_system_values(emp, month)
    transient = {}
    for code, name, sign, ctype, freq, cap in CRITERIA:
        doc = {"code": code, "name": name, "sign": sign, "type": ctype, "frequency": freq,
               "cap": cap, "employee_id": emp["id"], "year": year, "month": mon,
               "system_value": system.get(code, {}).get("value") if ctype == "automated" else None,
               "system_children": system.get(code, {}).get("children", []) if ctype == "automated" else [],
               "system_note": system.get(code, {}).get("note"),
               "entry_mode": "monthly", "manual_value": 0, "weekly": [], "instances": [],
               "child_overrides": {}, "override_value": None, "transient": True}
        doc["final_value"] = _resolve_final(doc)
        transient[code] = doc
    return transient


def _week_count(L_value: int, W: int, per_week: int, label: str, review: list) -> int:
    """Qualifying week count from a monthly manual total, V1 or V2 scale."""
    v = int(round(float(L_value or 0)))
    if v <= 0:
        return 0
    if v <= W:
        return v                      # V1 scale: one star per qualifying week
    if per_week and v % per_week == 0 and v // per_week <= W:
        return v // per_week          # V2 scale: per-week weight
    review.append(f"{label} monthly total {v} cannot be resolved into whole weeks for W={W}")
    return min(W, v // max(per_week, 1))


def _weekly_count(line: dict, W: int, per_week: int, label: str, review: list) -> int:
    if (line.get("entry_mode") or "monthly") == "weekly" and line.get("weekly"):
        return sum(1 for w in line["weekly"] if float(w.get("value") or 0) > 0)
    if line.get("override_value") is not None:
        return _week_count(line["override_value"], W, per_week, label, review)
    return _week_count(line.get("manual_value") or 0, W, per_week, label, review)


def _research_weekly(line: dict, review: list) -> list:
    """Weekly research tier (0..3) from the actual weekly average, honouring an
    explicit weekly override. Missing data is flagged, never penalised."""
    out = []
    overrides = line.get("child_overrides") or {}
    for ch in line.get("system_children") or []:
        ov = overrides.get(ch.get("key"))
        if ov is not None and ov.get("value") is not None:
            tier = max(0, min(3, int(round(float(ov["value"])))))
            source = "override"
        else:
            avg = ch.get("avg_minutes") if ch.get("eligible_days") else None
            if not ch.get("eligible_days"):
                review.append(f"Week {ch.get('week')} has no valid research day — review required")
            tier = v2.research_tier(avg)
            source = "system"
        out.append({"week": ch.get("week"), "start": ch.get("start"), "end": ch.get("end"),
                    "eligible_days": ch.get("eligible_days"), "avg_minutes": ch.get("avg_minutes"),
                    "avg_hhmm": ch.get("avg_hhmm"), "award": tier, "source": source})
    return out


def _extra_dates(line: dict) -> list:
    overrides = line.get("child_overrides") or {}
    dates = []
    for ch in line.get("system_children") or []:
        ov = overrides.get(ch.get("key"))
        value = ov["value"] if (ov and ov.get("value") is not None) else ch.get("value", 1)
        if float(value or 0) > 0:
            dates.append({"date": ch.get("date"), "kind": ch.get("kind"), "work": ch.get("work")})
    return dates


def _late_count(lines: dict) -> int:
    n09 = lines.get("N09") or {}
    return sum(1 for c in (n09.get("system_children") or []) if c.get("counted"))


def _emergency_equivalent(lines: dict) -> float:
    """Qualifying emergency leave equivalent days (Full Day 1.0 / Half Day 0.5)."""
    n03 = lines.get("N03") or {}
    seen, total = set(), 0.0
    for c in n03.get("system_children") or []:
        key = c.get("leave_id") or c.get("key")
        if key in seen:
            continue
        seen.add(key)
        total += float(c.get("equivalent") or 0)
    return round(total, 2)


def _findings_value(line: dict, findings: list) -> tuple:
    """V2 finding total for one criterion, honouring per-event child overrides."""
    overrides = line.get("child_overrides") or {}
    total, applied = 0, []
    for f in findings:
        ov = overrides.get(f["key"])
        if ov is not None and ov.get("value") is not None:
            value = float(ov["value"])
            source = "override"
        else:
            value = float(f["value"])
            source = "system"
        total += value
        applied.append({**f, "final": value, "source": source})
    return total, applied


def _deductions(lines: dict, findings: Optional[dict] = None) -> dict:
    """Each verified finding once, as a magnitude. Overrides (original -d or 0)
    are honoured. N03 uses the V2 trigger: emergency leave equivalent days > 2.0."""
    rows, total = [], 0
    late_dates = _late_count(lines)
    detail: dict = {}
    for code in DEDUCTION_CODES:
        line = lines.get(code)
        if not line:
            continue
        value = float(line.get("final_value") or 0)
        if findings is not None and code in V2_FINDING_CODES and line.get("override_value") is None:
            value, detail[code] = _findings_value(line, findings[V2_FINDING_CODES[code]])
        if code == "N04" and line.get("override_value") is None:
            # V2: a week with no valid research record is flagged, never penalised.
            waived = {k for k, ov in (line.get("child_overrides") or {}).items()
                      if ov and float(ov.get("value") or 0) == 0}
            weeks = 0
            for ch in line.get("system_children") or []:
                if not ch.get("eligible_days"):
                    continue
                avg = ch.get("avg_minutes")
                if avg is None or avg >= v2.RESEARCH_SHORTFALL_MINUTES:
                    continue
                if ch.get("key") in waived:
                    continue
                weeks += 1
            value = -weeks
        if code == "N03" and line.get("override_value") is None:
            # V2: emergency leave equivalent days only — late arrivals are N09's.
            value = -3 if _emergency_equivalent(lines) > 2.0 else 0
        magnitude = abs(int(round(value)))
        if magnitude:
            total += magnitude
        rows.append({"code": code, "name": CRITERIA_MAP[code][1], "value": -magnitude,
                     "system_value": line.get("system_value"),
                     "override_value": line.get("override_value"),
                     "events": (len(detail[code]) if code in detail else
                                (len(line.get("instances") or []) if code in ("N07", "N08")
                                 else len([c for c in (line.get("system_children") or [])
                                           if c.get("value") or c.get("counted")]))),
                     "findings": detail.get(code, []),
                     "flag": bool(magnitude) and code in FLAG_CODES})
    return {"rows": rows, "total": total,
            "flags": [r["code"] for r in rows if r["flag"]],
            "late_dates": late_dates}


# ------------------------------------------------- six-week month handling
def _is_partial(bucket: dict, full_days: int) -> bool:
    return len(bucket.get("days") or []) < full_days


def _merge_research_children(children: list, w_first: int, w_last: int, label: str) -> list:
    """Combine the first and last partial weeks into ONE weekly record using
    total valid minutes / total valid attended days (never an average of
    averages)."""
    first = next((c for c in children if c.get("week") == w_first), None)
    last = next((c for c in children if c.get("week") == w_last), None)
    if first is None and last is None:
        return children
    parts = [c for c in (first, last) if c is not None]
    days = sum(int(c.get("eligible_days") or 0) for c in parts)
    minutes = 0
    for c in parts:
        if c.get("total_minutes") is not None:
            minutes += float(c["total_minutes"])
        elif c.get("avg_minutes") is not None and c.get("eligible_days"):
            minutes += float(c["avg_minutes"]) * int(c["eligible_days"])
    avg = round(minutes / days, 2) if days else None
    base = first or last
    combined = {
        **base,
        "week": w_first,
        "start": (first or last).get("start"),
        "end": (last or first).get("end"),
        "eligible_days": days,
        "total_minutes": minutes,
        "avg_minutes": avg,
        "avg_hhmm": _minutes_to_hhmm(avg) if avg is not None else None,
        "combined": True,
        "combined_from": [{"week": c.get("week"), "start": c.get("start"), "end": c.get("end"),
                           "eligible_days": c.get("eligible_days"),
                           "avg_minutes": c.get("avg_minutes")} for c in parts],
        "label": label,
    }
    rest = [c for c in children if c.get("week") not in (w_first, w_last)]
    return [combined] + sorted(rest, key=lambda c: c.get("week") or 0)


def _merge_weekly_entries(entries: list, w_first: int, w_last: int, starts: dict,
                          label: str, review: list, criterion: str) -> list:
    """One combined weekly assessment for the first and last partial weeks."""
    first = [w for w in entries if w.get("week") == w_first]
    last = [w for w in entries if w.get("week") == w_last]
    if not first and not last:
        return entries
    f_val = max([float(w.get("value") or 0) for w in first], default=0.0)
    l_val = max([float(w.get("value") or 0) for w in last], default=0.0)
    if first and last and f_val != l_val:
        review.append(f"{criterion}: week {w_first} and week {w_last} are combined but hold "
                      f"different manual decisions ({f_val:g} and {l_val:g}) — Admin review required")
    combined = {**(first[0] if first else last[0]), "week": w_first,
                "start": starts.get(w_first), "end": starts.get(f"{w_last}:end"),
                "value": max(f_val, l_val), "combined": True, "label": label}
    rest = [w for w in entries if w.get("week") not in (w_first, w_last)]
    return [combined] + sorted(rest, key=lambda w: w.get("week") or 0)


def _combine_six_weeks(buckets: list, lines: dict, review: list):
    """V2 only. Six original review weeks with partial first and last weeks are
    mapped to five effective calculation weeks: original W1 + W6 become
    effective week 1 and the existing five-week calculation is used.

    The original V1 calendar and the stored weekly records are never changed —
    the mapping lives inside this calculation layer and keeps the original week
    references for tracking and audit.
    """
    if len(buckets) != 6:
        return buckets, lines, None
    full_days = max(len(b.get("days") or []) for b in buckets)
    first, last = buckets[0], buckets[-1]
    if not (_is_partial(first, full_days) and _is_partial(last, full_days)):
        return buckets, lines, None
    w_first, w_last = first["week"], last["week"]
    label = f"Week {w_first} (Combined — Week {w_first} & Week {w_last})"
    combined_days = list(first.get("days") or []) + list(last.get("days") or [])
    eff = [{**first, "week": w_first, "start": first["start"], "end": last["end"],
            "days": combined_days, "combined": True, "label": label,
            "combined_from": [{"week": b["week"], "start": b["start"], "end": b["end"],
                               "days": len(b.get("days") or [])} for b in (first, last)]}]
    eff += [{**b} for b in buckets[1:-1]]
    starts = {w_first: first["start"], f"{w_last}:end": last["end"]}

    merged = dict(lines)
    for code in ("P05", "N04"):
        line = lines.get(code)
        if line and line.get("system_children"):
            merged[code] = {**line,
                            "system_children": _merge_research_children(
                                line["system_children"], w_first, w_last, label)}
    for code, name in (("P04", "Learning"), ("P02", "Performance")):
        line = lines.get(code)
        if line and line.get("weekly"):
            merged[code] = {**line,
                            "weekly": _merge_weekly_entries(line["weekly"], w_first, w_last,
                                                            starts, label, review, name)}
    mapping = {
        "original_weeks": [{"week": b["week"], "start": b["start"], "end": b["end"],
                            "days": len(b.get("days") or [])} for b in buckets],
        "effective_weeks": len(eff),
        "combined_week": {"effective_week": w_first, "label": label,
                          "dates": sorted(d.isoformat() for d in combined_days),
                          "from_weeks": [w_first, w_last]},
    }
    review.append(f"Original week {w_first} and week {w_last} are partial and were combined into "
                  f"one effective calculation week (5 effective weeks)")
    return eff, merged, mapping


def v2_eligible_window_start(emp: dict, month: str):
    """First assessed day of the reward month for V2 (shared by every V2 path)."""
    m_start, _ = _month_bounds(month)
    conf = _parse_iso(emp.get("confirmation_date"))
    if not conf:
        return m_start
    effective_conf = date(conf.year, conf.month, 1)       # confirmation month, day 1
    join = _parse_iso(emp.get("date_of_joining"))
    if join and join > effective_conf:
        effective_conf = join
    return max(m_start, effective_conf)


async def compute_v2(emp: dict, month: str, salary: Optional[dict] = None,
                     use_snapshot: bool = True, lines_override: Optional[dict] = None) -> dict:
    """Full V2 result for one employee/month. Pure read — never writes.

    A finalized month is served from the stored snapshot so later changes to
    salary, attendance, leave validity, research hours or team membership can
    never alter a signed-off result. `lines_override` lets the import preview
    score proposed changes through this same engine without touching the DB.
    """
    if use_snapshot:
        snap = await db.brsf_v2_results.find_one(
            {"employee_id": emp["id"], "month": month, "finalized": True},
            {"_id": 0, "result": 1})
        if snap and snap.get("result"):
            return {**snap["result"], "from_snapshot": True}
    review: list = []
    m_start, m_end = _month_bounds(month)
    # V2 only: an employee confirmed on ANY day of the selected month is assessed from the
    # first day of that confirmation month, so a mid-month confirmation never shortens the
    # month's assessment calendar. Joining and employment end still bound the window, and
    # the stored confirmation date itself is never changed.
    # The assessment calendar always comes from the COMPLETE selected month: an individual's
    # joining, confirmation, attendance, leave or relieving never changes the week count.
    # Evidence itself stays limited to the employee's eligible window (handled upstream).
    original_buckets = _week_buckets(m_start, m_end)
    lines = lines_override if lines_override is not None else await _lines_for(emp, month)
    buckets, lines, six_week_map = _combine_six_weeks(original_buckets, lines, review)
    W = v2.available_weeks(buckets)
    if v2.w_needs_review(W):
        review.append(f"{W} review week(s) derived for this month — configuration needs review")
    attendance_line = lines.get("P01") or {}
    attendance_star = v2.ATTENDANCE_STARS if float(attendance_line.get("final_value") or 0) > 0 else 0

    # An authorized monthly aggregate is a reporting figure: recognition keeps counting
    # the verified weekly achievements, so the aggregate is ignored for L and P.
    def _verified_line(code):
        line = dict(lines.get(code) or {})
        if line.get("excel_raw_stars") is not None:
            line.pop("manual_value", None)
            line.pop("override_value", None)
        return line

    L = _weekly_count(_verified_line("P04"), W, v2.LEARNING_WEEK_STARS, "Learning", review)
    P = _weekly_count(_verified_line("P02"), W, v2.PERFORMANCE_WEEK_STARS, "Performance", review)
    innovation = max(0, min(v2.INNOVATION_STARS,
                            int(round(float((lines.get("P03") or {}).get("final_value") or 0)))))
    own_line = lines.get(OWNERSHIP_CODE) or {}
    ownership = max(0, min(v2.OWNERSHIP_MAX, int(round(float(own_line.get("final_value") or 0)))))

    research_weekly = _research_weekly(lines.get("P05") or {}, review)
    R = sum(w["award"] for w in research_weekly)
    extra_dates = _extra_dates(lines.get("P06") or {})
    E = len(extra_dates)
    findings = await v2leave.leave_findings(emp, month)
    review.extend(findings["review"])
    ded = _deductions(lines, findings)

    research_override = None
    p05 = lines.get("P05") or {}
    if p05.get("override_value") is not None:
        research_override = max(0, min(10, int(round(float(p05["override_value"])))))
    extra_override = None
    p06 = lines.get("P06") or {}
    if p06.get("override_value") is not None:
        extra_override = max(0, min(v2.EXTRA_EFFORT_CAP, int(round(float(p06["override_value"])))))

    if W <= 0:
        review.append("No available review week for this month — calculation skipped")
        breakdown = {"W": 0, "score": 0}
        rating = {"rating": 0, "level": "Review Required", "k": 0, "payout_percent": 0.0,
                  "fallback_reason": "No available review week", "review": "data"}
        rec = {"team_contribution": 0, "individual_recognition": 0, "recognition_research_weeks": 0}
    else:
        # A monthly Learning / Performance figure entered by an authorized Admin is
        # already the FINAL EFFECTIVE monthly score — it is never normalized again.
        learning_override = performance_override = None
        l_raw = (lines.get("P04") or {}).get("excel_raw_stars")
        if l_raw is not None:
            learning_override = max(0, min(int(l_raw), v2.LEARNING_PAYABLE_MAX))
            review.append(f"Learning monthly score of {learning_override} applied as an authorized "
                          f"monthly entry")
        p_raw = (lines.get("P02") or {}).get("excel_raw_stars")
        if p_raw is not None:
            performance_override = max(0, min(int(p_raw), v2.PERFORMANCE_PAYABLE_MAX))
            review.append(f"Performance monthly score of {performance_override} applied as an "
                          f"authorized monthly entry")
        breakdown = v2.score_breakdown(
            attendance_star=attendance_star, L=L, P=P, W=W, R=R, innovation=innovation,
            ownership=ownership, extra_days=E, deduction_total=ded["total"],
            research_payable_override=research_override, extra_payable_override=extra_override,
            learning_payable_override=learning_override,
            performance_payable_override=performance_override)
        rating = v2.rating_for(breakdown["score"], E)
        rec = v2.recognition(attendance_star=attendance_star,
                             research_weekly=[w["award"] for w in research_weekly],
                             extra_days=E, L=L, P=P, innovation=innovation, R=R,
                             deduction_total=ded["total"])

    # ---- money
    days_in_month = monthrange(m_start.year, m_start.month)[1]
    join = _parse_iso(emp.get("date_of_joining"))
    exit_date = _parse_iso(emp.get("inactive_date"))
    first_day = max(m_start, join) if join and join > m_start else m_start
    last_day = min(m_end, exit_date) if exit_date and exit_date < m_end else m_end
    eligible_days = (last_day - first_day).days + 1
    partial = eligible_days < days_in_month
    if partial and not (join or exit_date):
        review.append("Employment dates are missing for a partial month — review required")

    salary = salary if salary is not None else await applicable_salary(emp["id"], month)
    gross = salary.get("gross_salary") if salary else None
    money_block = {
        "eligible_gross": gross,
        "salary_effective_month": salary.get("effective_month") if salary else None,
        "employment_adjustment": None, "applicable_basis": None, "cap": None,
        "payout_percent": rating["payout_percent"], "reward_amount": None,
        "learning_share": None, "attendance_share": None,
        "configuration_status": ("Configuration Review Required" if v2.w_needs_review(W)
                                 else "Configured" if salary else "Pending Salary Configuration"),
    }
    if v2.w_needs_review(W):
        # Only W=4 and W=5 carry approved V2 formulas. Any other calendar
        # configuration is flagged and its monetary reward is withheld for
        # review instead of applying an unapproved formula.
        review.append(f"{W} review week(s) is outside the approved W=4 / W=5 configuration — "
                      "the monetary reward is withheld until the calendar is reviewed")
    elif gross is not None:
        basis = v2.prorate_gross(gross, eligible_days, days_in_month) if partial else gross
        cap = v2.cap_for_gross(basis)
        amount = v2.reward_amount(cap, rating["k"])
        split = v2.split_amount(amount)
        money_block.update({
            "employment_adjustment": (f"Prorated {eligible_days}/{days_in_month} calendar day(s)"
                                      if partial else None),
            "applicable_basis": float(v2.money(basis)), "cap": cap,
            "reward_amount": float(amount),
            "learning_share": split["learning_share"],
            "attendance_share": split["attendance_share"],
        })
    else:
        review.append("Eligible gross salary is not configured — monetary approval is blocked")

    lock = await month_lock(month)
    return {
        "employee": {k: emp.get(k) for k in ("id", "full_name", "custom_employee_id", "emp_id",
                                             "team", "department", "designation",
                                             "employee_status", "confirmation_date",
                                             "date_of_joining", "inactive_date")},
        "month": month, "version": v2.version_for_month(month),
        "six_week_mapping": six_week_map,
        "weeks": [{"week": b["week"], "start": b["start"], "end": b["end"],
                   "label": b.get("label"), "combined": bool(b.get("combined")),
                   "combined_from": b.get("combined_from"),
                   "working_days": len(b["days"])} for b in buckets],
        "W": W, "attendance_star": attendance_star,
        "learning_weeks": L, "performance_weeks": P,
        "innovation": innovation, "ownership": ownership,
        "research_weekly": research_weekly, "R": R,
        "extra_effort_dates": extra_dates, "extra_days": E,
        "breakdown": breakdown, "deductions": ded["rows"],
        "deduction_total": -ded["total"], "unsafe_flags": ded["flags"],
        "late_dates": ded["late_dates"],
        "score": breakdown.get("score", 0),
        "rating": rating["rating"], "level": rating["level"],
        "fallback_reason": rating.get("fallback_reason"),
        "review_action": rating.get("review"),
        "recognition": rec, "money": money_block,
        "leave_findings": findings,
        "review_flags": review,
        "calculated": not any(l.get("transient") for l in lines.values()),
        "finalized": bool(lock),
        "finalized_at": (lock or {}).get("finalized_at"),
    }


def _require_v2(month: str):
    if not v2.is_v2(month):
        raise HTTPException(
            status_code=400,
            detail=f"{month} is a V1 reward month. Star Reward V2 variable pay applies from "
                   f"{v2.V2_FIRST_MONTH} onwards; use the existing V1 views for earlier months.")


async def _variable_pay_rows(month: str, search: str, team: str, status: str) -> list:
    emps = await eligible_employees(month)
    if team and team != "All":
        emps = [e for e in emps if (e.get("team") or "") == team]
    if status and status != "All":
        emps = [e for e in emps if (e.get("employee_status") or "Active") == status]
    if search:
        q = search.strip().lower()
        emps = [e for e in emps if q in (e.get("full_name") or "").lower()
                or q in str(e.get("custom_employee_id") or "").lower()
                or q in str(e.get("emp_id") or "").lower()]
    return [await compute_v2(e, month) for e in emps]


def _flat(row: dict) -> dict:
    b, m, rec = row["breakdown"], row["money"], row["recognition"]
    return {
        "employee_id": row["employee"]["id"],
        "custom_employee_id": row["employee"].get("custom_employee_id") or row["employee"].get("emp_id"),
        "full_name": row["employee"]["full_name"], "team": row["employee"].get("team"),
        "department": row["employee"].get("department"),
        "employee_status": row["employee"].get("employee_status"),
        "confirmation_date": row["employee"].get("confirmation_date"),
        "month": row["month"], "version": row["version"], "W": row["W"],
        "attendance_star": row["attendance_star"],
        "learning_weeks": row["learning_weeks"], "performance_weeks": row["performance_weeks"],
        "payable_learning": b.get("payable_learning"), "payable_performance": b.get("payable_performance"),
        "innovation": row["innovation"], "ownership": row["ownership"],
        "R": row["R"], "N": b.get("N"), "payable_research": b.get("payable_research"),
        "extra_days": row["extra_days"], "payable_extra_effort": b.get("payable_extra_effort"),
        "attendance_group": b.get("attendance_group"), "learning_group": b.get("learning_group"),
        "deduction_total": row["deduction_total"], "score": row["score"],
        "rating": row["rating"], "level": row["level"],
        "payout_percent": m["payout_percent"], "eligible_gross": m["eligible_gross"],
        "salary_effective_month": m["salary_effective_month"],
        "employment_adjustment": m["employment_adjustment"],
        "applicable_basis": m["applicable_basis"], "cap": m["cap"],
        "reward_amount": m["reward_amount"], "learning_share": m["learning_share"],
        "attendance_share": m["attendance_share"],
        "configuration_status": m["configuration_status"],
        "individual_recognition": rec["individual_recognition"],
        "team_contribution": rec["team_contribution"],
        "unsafe_flags": len(row["unsafe_flags"]), "late_dates": row["late_dates"],
        "fallback_reason": row["fallback_reason"], "review_flags": row["review_flags"],
        "calculated": row["calculated"], "finalized": row["finalized"],
    }


@api_router.get("/brsf/v2/variable-pay")
async def variable_pay(month: str, search: str = "", team: str = "", status: str = "",
                       page: int = 1, limit: int = 25, sort_by: str = "full_name",
                       sort_dir: str = "asc", current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    _require_v2(month)
    rows = [_flat(r) for r in await _variable_pay_rows(month, search, team, status)]
    reverse = (sort_dir or "asc").lower() == "desc"

    def sk(r):
        v = r.get(sort_by or "full_name")
        return (0, v, "") if isinstance(v, (int, float)) else (1, 0, str(v or "").lower())
    rows.sort(key=sk, reverse=reverse)

    # team averages use every eligible member of the team for that month
    all_rows = rows if not (search or team or status) else [
        _flat(r) for r in await _variable_pay_rows(month, "", "", "")]
    teams: dict = {}
    for r in all_rows:
        teams.setdefault(r["team"] or "Unassigned", []).append(r["team_contribution"])
    averages = {t: v2.team_average(vals) for t, vals in teams.items()}
    best = max(averages.items(), key=lambda kv: (kv[1] is not None, kv[1] or 0), default=(None, None))
    for r in rows:
        r["team_average"] = averages.get(r["team"] or "Unassigned")

    total = len(rows)
    page, limit = max(int(page), 1), max(min(int(limit), 200), 1)
    start = (page - 1) * limit
    pending_salary = sum(1 for r in all_rows if r["configuration_status"] != "Configured")
    return {
        "month": month, "version": "V2", "rows": rows[start:start + limit], "total": total,
        "page": page, "limit": limit, "pages": max((total + limit - 1) // limit, 1),
        "teams": sorted(teams.keys()),
        "team_averages": averages, "top_team": best[0],
        "summary": {
            "eligible": len(all_rows), "pending_salary": pending_salary,
            "monetary_approval_blocked": pending_salary > 0,
            "total_reward": round(sum(r["reward_amount"] or 0 for r in all_rows), 2),
            "needs_review": sum(1 for r in all_rows if r["review_flags"]),
        },
        "finalized": bool(await month_lock(month)),
    }


@api_router.get("/brsf/v2/variable-pay/{employee_id}")
async def variable_pay_detail(employee_id: str, month: str,
                              current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    _require_v2(month)
    emp = next((e for e in await eligible_employees(month) if e["id"] == employee_id), None)
    if not emp:
        raise HTTPException(status_code=400,
                            detail="Employee is not eligible for star rewards in this month")
    return await compute_v2(emp, month)


EXPORT_COLUMNS = [
    ("Employee ID", "custom_employee_id"), ("Employee Name", "full_name"),
    ("Department", "department"), ("Team", "team"), ("Status", "employee_status"),
    ("Confirmation Date", "confirmation_date"), ("Reward Month", "month"),
    ("Framework Version", "version"), ("Review Weeks (W)", "W"),
    ("Full Attendance", "attendance_star"),
    ("Learning Weeks (L)", "learning_weeks"), ("Payable Learning", "payable_learning"),
    ("Performance Weeks (P)", "performance_weeks"), ("Payable Performance", "payable_performance"),
    ("Innovation", "innovation"), ("Ownership", "ownership"),
    ("Raw Research (R)", "R"), ("Normalized Research (N)", "N"),
    ("Payable Research", "payable_research"),
    ("Extra Effort Dates (E)", "extra_days"), ("Payable Extra Effort", "payable_extra_effort"),
    ("Attendance Group", "attendance_group"), ("Learning Group", "learning_group"),
    ("Deductions", "deduction_total"), ("Final Score (S)", "score"),
    ("Rating", "rating"), ("Level", "level"), ("Payout Rate (%)", "payout_percent"),
    ("Eligible Gross (INR)", "eligible_gross"), ("Salary Effective Month", "salary_effective_month"),
    ("Employment Adjustment", "employment_adjustment"), ("Applicable Basis (INR)", "applicable_basis"),
    ("20% Cap (INR)", "cap"), ("Reward Amount (INR)", "reward_amount"),
    ("Learning Share (INR)", "learning_share"), ("Attendance Share (INR)", "attendance_share"),
    ("Individual Recognition", "individual_recognition"),
    ("Team Contribution", "team_contribution"), ("Team Average", "team_average"),
    ("Unsafe Flags", "unsafe_flags"), ("Counted Late Dates", "late_dates"),
    ("Configuration Status", "configuration_status"), ("Payout Note", "fallback_reason"),
    ("Review Flags", "review_flags"), ("Calculated", "calculated"), ("Finalized", "finalized"),
]


@api_router.get("/brsf/v2/variable-pay/export/xlsx")
async def export_variable_pay(month: str, search: str = "", team: str = "", status: str = "",
                              current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    _require_v2(month)
    rows = [_flat(r) for r in await _variable_pay_rows(month, search, team, status)]
    teams: dict = {}
    for r in rows:
        teams.setdefault(r["team"] or "Unassigned", []).append(r["team_contribution"])
    averages = {t: v2.team_average(v) for t, v in teams.items()}
    wb = Workbook()
    ws = wb.active
    ws.title = "Variable Pay"
    ws.append([f"BluBridge HRMS — Star Reward V2 Variable Pay ({month})"])
    ws.append([])
    ws.append([c[0] for c in EXPORT_COLUMNS])
    head = ws.max_row
    for r in sorted(rows, key=lambda x: (x["full_name"] or "").lower()):
        r["team_average"] = averages.get(r["team"] or "Unassigned")
        line = []
        for _, key in EXPORT_COLUMNS:
            v = r.get(key)
            if isinstance(v, list):
                v = "; ".join(str(x) for x in v)
            elif isinstance(v, bool):
                v = "Yes" if v else "No"
            line.append(v)
        ws.append(line)
    weeks_note = ", ".join(f"W{w['week']} {w['start']}→{w['end']}"
                           for w in (await _variable_pay_rows(month, "", "", ""))[0]["weeks"]) if rows else ""
    ws.append([])
    ws.append(["Week ranges", weeks_note])
    for c in range(1, len(EXPORT_COLUMNS) + 1):
        cell = ws.cell(row=head, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="063C88")
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = max(len(EXPORT_COLUMNS[c - 1][0]) + 3, 15)
    ws.freeze_panes = ws.cell(row=head + 1, column=3)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition":
                                      f'attachment; filename="star-reward-v2-variable-pay-{month}.xlsx"',
                                      "Cache-Control": "no-store"})


@api_router.get("/brsf/v2/historical-preview")
async def historical_preview(month: str, current_user: dict = Depends(get_current_user)):
    """Read-only comparison of the stored V1-weighted totals against the proposed
    V2 result. Nothing is written, and finalized months are reported as protected."""
    _require_star_admin(current_user)
    _require_v2(month)
    year, mon = _month_key(month)
    lock = await month_lock(month)
    emps = await eligible_employees(month)
    rows, counts = [], {"inspected": 0, "eligible": 0, "unchanged": 0, "protected": 0,
                        "missing_salary": 0, "needs_review": 0}
    for e in emps:
        counts["inspected"] += 1
        stored = [l async for l in db.brsf_star_lines.find(
            {"employee_id": e["id"], "year": year, "month": mon}, {"_id": 0})]
        old_pos = round(sum(l.get("final_value") or 0 for l in stored if l.get("sign", 1) > 0), 2)
        old_neg = round(sum(l.get("final_value") or 0 for l in stored if l.get("sign", 1) < 0), 2)
        new = await compute_v2(e, month)
        counts["eligible"] += 1
        if lock:
            counts["protected"] += 1
        if new["money"]["eligible_gross"] is None:
            counts["missing_salary"] += 1
        if new["review_flags"]:
            counts["needs_review"] += 1
        if stored and round(old_pos + old_neg, 2) == new["score"]:
            counts["unchanged"] += 1
        rows.append({
            "employee_id": e["id"],
            "custom_employee_id": e.get("custom_employee_id") or e.get("emp_id"),
            "full_name": e.get("full_name"), "team": e.get("team"),
            "old_version": "V1", "new_version": "V2",
            "old_positive": old_pos, "old_negative": old_neg,
            "old_total": round(old_pos + old_neg, 2) if stored else None,
            "W": new["W"], "new_score": new["score"], "new_rating": new["rating"],
            "new_level": new["level"],
            "learning_weeks": new["learning_weeks"], "payable_learning": new["breakdown"].get("payable_learning"),
            "performance_weeks": new["performance_weeks"],
            "payable_performance": new["breakdown"].get("payable_performance"),
            "innovation": new["innovation"], "ownership": new["ownership"],
            "R": new["R"], "N": new["breakdown"].get("N"),
            "payable_research": new["breakdown"].get("payable_research"),
            "extra_days": new["extra_days"], "deduction_total": new["deduction_total"],
            "protected_overrides": [l["code"] for l in stored if l.get("override_value") is not None],
            "cap": new["money"]["cap"], "reward_amount": new["money"]["reward_amount"],
            "configuration_status": new["money"]["configuration_status"],
            "review_flags": new["review_flags"],
            "locked": bool(lock), "has_stored_lines": bool(stored),
        })
    token = str(uuid.uuid4())
    await db.brsf_v2_preview.update_one(
        {"token": token},
        {"$set": {"token": token, "month": month, "created_dt": datetime.utcnow(),
                  "created_by": current_user.get("id"),
                  "scores": {r["employee_id"]: r["new_score"] for r in rows}}},
        upsert=True)
    return {"month": month, "read_only": True, "finalized": bool(lock), "counts": counts,
            "rows": rows, "preview_token": token,
            "note": "Preview only — V2 results are derived from the stored verified achievements. "
                    "No stored star record, override, deletion or finalized month is modified."}


# --------------------------------------------------------------- V2 snapshots
async def snapshot_month(month: str, user: dict) -> dict:
    """Freeze the derived V2 result of every eligible employee for a finalized
    month. Called from the existing V1 finalize flow — V1 star lines stay the
    source of truth, the snapshot only protects the derived V2 outcome."""
    if not v2.is_v2(month):
        return {"snapshots": 0, "monetary_complete": None}
    emps = await eligible_employees(month)
    now = get_ist_now().isoformat()
    by = user.get("full_name") or user.get("username")
    pending = []
    for e in emps:
        result = await compute_v2(e, month, use_snapshot=False)
        if result["money"]["configuration_status"] != "Configured":
            pending.append(result["employee"].get("custom_employee_id") or e["id"])
        await db.brsf_v2_results.update_one(
            {"employee_id": e["id"], "month": month},
            {"$set": {"employee_id": e["id"], "month": month, "version": "V2",
                      "result": result, "finalized": True, "finalized_by": by,
                      "finalized_at": now,
                      "monetary_finalized": result["money"]["configuration_status"] == "Configured",
                      "score": result["score"], "rating": result["rating"],
                      "reward_amount": result["money"]["reward_amount"]}},
            upsert=True)
    await db.brsf_v2_month_status.update_one(
        {"month": month},
        {"$set": {"month": month, "snapshot_at": now, "snapshot_by": by,
                  "employee_count": len(emps), "pending_salary": pending,
                  "monetary_complete": not pending}},
        upsert=True)
    return {"snapshots": len(emps), "monetary_complete": not pending, "pending_salary": pending}


@api_router.post("/brsf/v2/monetary/approve")
async def approve_monetary_batch(payload: dict = Body(...),
                                 current_user: dict = Depends(get_current_user)):
    """Authorized sign-off of the monetary reward batch. Blocked while any
    eligible employee has no configured gross salary — a missing salary is never
    treated as a valid zero reward."""
    _require_star_admin(current_user)
    month = str(payload.get("month") or "")
    _require_v2(month)
    rows = await _variable_pay_rows(month, "", "", "")
    pending = [{"employee_id": r["employee"]["id"],
                "name": r["employee"]["full_name"],
                "custom_employee_id": r["employee"].get("custom_employee_id")}
               for r in rows if r["money"]["configuration_status"] != "Configured"]
    if pending:
        raise HTTPException(
            status_code=400,
            detail=f"{len(pending)} employee(s) have no configured eligible gross salary. "
                   "Configure the salary or exclude them before approving the reward batch.")
    if not await month_lock(month):
        raise HTTPException(status_code=400,
                            detail="Finalize the month before approving the monetary reward batch")
    total = round(sum(r["money"]["reward_amount"] or 0 for r in rows), 2)
    now = get_ist_now().isoformat()
    by = current_user.get("full_name") or current_user.get("username")
    await db.brsf_v2_month_status.update_one(
        {"month": month},
        {"$set": {"month": month, "monetary_approved": True, "monetary_approved_by": by,
                  "monetary_approved_at": now, "monetary_total": total,
                  "monetary_employee_count": len(rows)}},
        upsert=True)
    return {"success": True, "month": month, "employees": len(rows), "total_reward": total,
            "message": f"Monetary reward batch approved for {len(rows)} employee(s)."}


@api_router.post("/brsf/v2/historical/apply")
async def historical_apply(payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
    """Persist the previewed V2 results after explicit authorized confirmation.

    The original V1 star lines are never rewritten — the approved V2 outcome is
    recorded separately. Eligible employees that have no star lines yet get the
    existing V1 generation run for them (automatic criteria only; manual
    achievements are never fabricated).
    """
    _require_star_admin(current_user)
    month = str(payload.get("month") or "")
    _require_v2(month)
    token = str(payload.get("preview_token") or "")
    if not payload.get("confirm"):
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    preview = await db.brsf_v2_preview.find_one({"token": token, "month": month}, {"_id": 0})
    if not preview:
        raise HTTPException(status_code=400,
                            detail="Open the historical preview again — no current preview to confirm")
    if await month_lock(month):
        raise HTTPException(status_code=400,
                            detail=f"{month} is finalized. Reopen the month before applying V2 results.")

    from brsf_stars import sync_lines
    emps = await eligible_employees(month)
    now = get_ist_now().isoformat()
    by = current_user.get("full_name") or current_user.get("username")
    year, mon = _month_key(month)
    applied, generated, skipped, stale = 0, 0, [], []
    for e in emps:
        expected = (preview.get("scores") or {}).get(e["id"])
        has_lines = await db.brsf_star_lines.count_documents(
            {"employee_id": e["id"], "year": year, "month": mon}, limit=1)
        if not has_lines:
            await sync_lines(e, month)
            generated += 1
        result = await compute_v2(e, month, use_snapshot=False)
        if expected is not None and expected != result["score"]:
            stale.append({"employee_id": e["id"], "name": e.get("full_name"),
                          "preview_score": expected, "current_score": result["score"]})
            continue
        existing = await db.brsf_v2_results.find_one({"employee_id": e["id"], "month": month},
                                                    {"_id": 0, "finalized": 1})
        if existing and existing.get("finalized"):
            skipped.append(e["id"])
            continue
        await db.brsf_v2_results.update_one(
            {"employee_id": e["id"], "month": month},
            {"$set": {"employee_id": e["id"], "month": month, "version": "V2", "result": result,
                      "finalized": False, "applied": True, "applied_by": by, "applied_at": now,
                      "score": result["score"], "rating": result["rating"],
                      "reward_amount": result["money"]["reward_amount"]},
             "$push": {"history": {"action": "historical_apply", "by": by, "at": now,
                                   "score": result["score"]}}},
            upsert=True)
        applied += 1
    await db.brsf_v2_preview.delete_one({"token": token})
    await db.brsf_v2_audit.insert_one({
        "id": str(uuid.uuid4()), "month": month, "action": "historical_apply",
        "applied": applied, "generated_lines": generated, "skipped_finalized": len(skipped),
        "stale": stale, "by": by, "by_id": current_user.get("id"), "at": now})
    return {"success": True, "month": month, "applied": applied,
            "generated_star_lines": generated, "skipped_finalized": len(skipped),
            "stale": stale,
            "message": (f"V2 results recorded for {applied} employee(s)."
                        + (f" {len(stale)} record(s) changed since the preview and were skipped."
                           if stale else ""))}


# --------------------------------------------------------------- employee view
@api_router.get("/employee/star-rewards/v2")
async def employee_v2_view(month: str, current_user: dict = Depends(get_current_user)):
    """An employee's own V2 stars. No salary, cap, payout amount or monetary
    distribution is ever returned, and no other employee's record is reachable."""
    emp = await db.employees.find_one({"id": current_user.get("employee_id")}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee profile not found")
    _require_v2(month)
    if not any(e["id"] == emp["id"] for e in await eligible_employees(month)):
        raise HTTPException(status_code=400,
                            detail="You are not eligible for star rewards in this month")
    r = await compute_v2(emp, month)
    b = r["breakdown"]
    return {
        "month": month, "version": r["version"], "W": r["W"],
        "employee": {"full_name": emp.get("full_name"),
                     "custom_employee_id": emp.get("custom_employee_id") or emp.get("emp_id"),
                     "team": emp.get("team")},
        "attendance_star": r["attendance_star"], "learning_weeks": r["learning_weeks"],
        "payable_learning": b.get("payable_learning"),
        "performance_weeks": r["performance_weeks"],
        "payable_performance": b.get("payable_performance"),
        "innovation": r["innovation"], "ownership": r["ownership"],
        "research_weekly": [{"week": w["week"], "start": w["start"], "end": w["end"],
                             "avg_hhmm": w["avg_hhmm"], "award": w["award"]}
                            for w in r["research_weekly"]],
        "R": r["R"], "payable_research": b.get("payable_research"),
        "extra_days": r["extra_days"], "payable_extra_effort": b.get("payable_extra_effort"),
        "deductions": [{"code": d["code"], "name": d["name"], "value": d["value"]}
                       for d in r["deductions"] if d["value"]],
        "deduction_total": r["deduction_total"], "score": r["score"],
        "rating": r["rating"], "level": r["level"],
        "recognition": r["recognition"], "unsafe_flags": r["unsafe_flags"],
        "finalized": r["finalized"],
    }


async def ensure_v2_indexes():
    await db.brsf_v2_results.create_index([("employee_id", 1), ("month", 1)],
                                          unique=True, name="brsf_v2_result_unique")
    await db.brsf_v2_month_status.create_index("month", unique=True, name="brsf_v2_month_unique")
    await db.brsf_v2_preview.create_index("created_dt", name="brsf_v2_preview_ttl",
                                          expireAfterSeconds=6 * 3600)
