"""BRSF V2 — Variable Pay: derives V2 results from the EXISTING V1 criteria engine.

Nothing in the V1 data model is rewritten. Stored achievements (system values,
manual entries, child overrides, deletions, finalization) stay the source of
truth; this module re-weights them with the V2 rules, normalizes once, scores,
and applies the salary cap. Read endpoints never mutate stored stars.
"""
import io
from calendar import monthrange
from datetime import date
from typing import Optional

from fastapi import Depends, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from server import api_router, db, get_current_user
from brsf_stars import (
    CRITERIA, CRITERIA_MAP, _month_bounds, _parse_iso, _require_star_admin, _resolve_final,
    _week_buckets, compute_system_values, eligible_employees, month_lock,
)
import brsf_v2 as v2
from brsf_salary import applicable_salary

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
    n03 = lines.get("N03") or {}
    return round(sum(float(c.get("equivalent") or 0) for c in (n03.get("system_children") or [])), 2)


def _deductions(lines: dict) -> dict:
    """Each verified finding once, as a magnitude. Overrides (original -d or 0)
    are honoured. N03 uses the V2 trigger: emergency cases + counted late dates > 2."""
    rows, total = [], 0
    late_dates = _late_count(lines)
    for code in DEDUCTION_CODES:
        line = lines.get(code)
        if not line:
            continue
        value = float(line.get("final_value") or 0)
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
            combined = _emergency_equivalent(lines) + late_dates
            value = -3 if combined > 2 else 0
        magnitude = abs(int(round(value)))
        if magnitude:
            total += magnitude
        rows.append({"code": code, "name": CRITERIA_MAP[code][1], "value": -magnitude,
                     "system_value": line.get("system_value"),
                     "override_value": line.get("override_value"),
                     "events": (len(line.get("instances") or []) if code in ("N07", "N08")
                                else len([c for c in (line.get("system_children") or [])
                                          if c.get("value") or c.get("counted")])),
                     "flag": bool(magnitude) and code in FLAG_CODES})
    return {"rows": rows, "total": total,
            "flags": [r["code"] for r in rows if r["flag"]],
            "late_dates": late_dates}


async def compute_v2(emp: dict, month: str, salary: Optional[dict] = None) -> dict:
    """Full V2 result for one employee/month. Pure read — never writes."""
    review: list = []
    m_start, m_end = _month_bounds(month)
    conf = _parse_iso(emp.get("confirmation_date"))
    win_start = max(m_start, conf) if conf else m_start
    buckets = _week_buckets(win_start, m_end)
    W = v2.available_weeks(buckets)
    if v2.w_needs_review(W):
        review.append(f"{W} review week(s) derived for this month — configuration needs review")

    lines = await _lines_for(emp, month)
    attendance_line = lines.get("P01") or {}
    attendance_star = v2.ATTENDANCE_STARS if float(attendance_line.get("final_value") or 0) > 0 else 0

    L = _weekly_count(lines.get("P04") or {}, W, v2.LEARNING_WEEK_STARS, "Learning", review)
    P = _weekly_count(lines.get("P02") or {}, W, v2.PERFORMANCE_WEEK_STARS, "Performance", review)
    innovation = v2.INNOVATION_STARS if float((lines.get("P03") or {}).get("final_value") or 0) > 0 else 0
    own_line = lines.get(OWNERSHIP_CODE) or {}
    ownership = max(0, min(v2.OWNERSHIP_MAX, int(round(float(own_line.get("final_value") or 0)))))

    research_weekly = _research_weekly(lines.get("P05") or {}, review)
    R = sum(w["award"] for w in research_weekly)
    extra_dates = _extra_dates(lines.get("P06") or {})
    E = len(extra_dates)
    ded = _deductions(lines)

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
        breakdown = v2.score_breakdown(
            attendance_star=attendance_star, L=L, P=P, W=W, R=R, innovation=innovation,
            ownership=ownership, extra_days=E, deduction_total=ded["total"],
            research_payable_override=research_override, extra_payable_override=extra_override)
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
        "configuration_status": "Configured" if salary else "Pending Salary Configuration",
    }
    if gross is not None:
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
        "weeks": [{"week": b["week"], "start": b["start"], "end": b["end"],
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
    return {"month": month, "read_only": True, "finalized": bool(lock), "counts": counts,
            "rows": rows,
            "note": "Preview only — V2 results are derived from the stored verified achievements. "
                    "No stored star record, override, deletion or finalized month is modified."}
