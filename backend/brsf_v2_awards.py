"""BRSF V2 — Recognition awards, Unsafe Flag escalation alerts and the verified
No Show workflow (reward months from 2026-10).

Eligibility is identified automatically from the verified star data where the
evidence exists; everything else is raised for manual review. Nothing here pays
money, issues a voucher, writes a warning letter or changes employment status —
an authorized Admin approves, and the approval history is kept.
"""
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import Body, Depends, HTTPException

from server import api_router, db, get_current_user, get_ist_now
from brsf_stars import (
    _audit, _minutes_to_hhmm, _require_completed_month, _require_star_admin, _save_line,
    eligible_employees, month_lock, sync_lines,
)
import brsf_v2 as v2
import brsf_v2_leave as v2leave
from brsf_v2_api import _require_v2, compute_v2, _variable_pay_rows

# ------------------------------------------------------------------ catalogue
INDIVIDUAL_AWARDS = {
    "research_commitment": {
        "name": "Research Commitment Award", "reward": "₹4,000 voucher", "amount": 4000,
        "criteria": "Full attendance across the actual required working days and an average "
                    "qualifying research time of at least 9 hours 30 minutes",
    },
    "learning_champion": {
        "name": "Learning Champion", "reward": "₹2,000 voucher", "amount": 2000,
        "criteria": "Every applicable assigned learning opportunity of the month completed "
                    "with consistent participation (verification required)",
    },
    "recovery": {
        "name": "Recovery Award", "reward": "₹2,000 voucher", "amount": 2000,
        "criteria": "Moved from an Unsafe recognition score of 0 or below to at least 12 "
                    "Individual Recognition stars within 60 days",
    },
}

TEAM_AWARDS = {
    "team_excellence": {
        "name": "Team Excellence Award", "reward": "Team Lunch — ₹5,000", "amount": 5000,
        "period": "month", "criteria": "Highest monthly average Team Recognition score",
    },
    "research_cohesion": {
        "name": "Research Cohesion Award", "reward": "Team Outing — ₹10,000", "amount": 10000,
        "period": "quarter", "criteria": "No applicable Unsafe Flags in the qualifying quarter",
    },
    "research_exposure": {
        "name": "Research Exposure Award", "reward": "Travel Funding — ₹25,000", "amount": 25000,
        "period": "six_months", "criteria": "Elite average of at least 9 recognition stars "
                                            "for six months",
    },
    "collaboration": {
        "name": "Collaboration Award", "reward": "Lunch / Dinner — ₹3,000 per team", "amount": 3000,
        "period": "month", "criteria": "Verified joint completion of research milestones "
                                       "(manual verification)",
    },
    "research_publish": {
        "name": "Research Publish Award", "reward": "Management-approved cash prize", "amount": None,
        "period": "month", "criteria": "Verified exceptional research impact or publications "
                                       "(amount approved by management)",
    },
}

RECOVERY_WINDOW_DAYS = 60
RECOVERY_TARGET = 12
EXPOSURE_MONTHS = 6
EXPOSURE_MIN_AVERAGE = 9
NO_SHOW_STARS = -3
ESCALATIONS = [
    {"key": "counselling", "flags": 2, "months": 2, "action": "HR counselling"},
    {"key": "formal_warning", "flags": 3, "months": 3, "action": "Formal warning review"},
    {"key": "management_review", "flags": 4, "months": 4, "action": "Management review"},
]


def _month_add(month: str, delta: int) -> str:
    y, m = int(month[:4]), int(month[5:7])
    total = y * 12 + (m - 1) + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _month_range(month: str, count: int) -> list:
    return [_month_add(month, -i) for i in range(count - 1, -1, -1)]


def _quarter_months(month: str) -> list:
    y, m = int(month[:4]), int(month[5:7])
    first = ((m - 1) // 3) * 3 + 1
    return [f"{y:04d}-{first + i:02d}" for i in range(3)]


async def _approved(scope: str, month: str) -> dict:
    rows = await db.brsf_v2_awards.find({"scope": scope, "month": month}, {"_id": 0}).to_list(500)
    return {f"{r['award_key']}::{r['subject_id']}": r for r in rows}


# ------------------------------------------------------------- individual
async def _individual_candidates(month: str) -> list:
    rows = await _variable_pay_rows(month, "", "", "")
    approved = await _approved("individual", month)
    out = []
    for r in rows:
        emp = r["employee"]
        subject = emp["id"]
        research_avgs = [w["avg_minutes"] for w in r["research_weekly"]
                         if w.get("eligible_days") and w.get("avg_minutes") is not None]
        avg = round(sum(research_avgs) / len(research_avgs), 2) if research_avgs else None
        commitment_eligible = bool(r["attendance_star"] and avg is not None
                                   and avg >= v2.RESEARCH_SHORTFALL_MINUTES)
        missing_weeks = [w["week"] for w in r["research_weekly"]
                         if not w.get("eligible_days") or w.get("avg_minutes") is None]
        commitment_review = ("No valid research data — manual review" if not research_avgs
                             else (f"Week(s) {', '.join(str(w) for w in missing_weeks)} have no valid "
                                   "research record — verify before approving" if missing_weeks
                                   else None))
        learning_eligible = bool(r["W"] and r["learning_weeks"] >= r["W"])
        for key, eligible, note, evidence in (
            ("research_commitment", commitment_eligible, commitment_review,
             f"Full attendance: {'yes' if r['attendance_star'] else 'no'}; "
             f"average research {_minutes_to_hhmm(avg) if avg is not None else 'not available'}"),
            ("learning_champion", learning_eligible,
             None if r["W"] else "No available review week — manual review",
             f"{r['learning_weeks']} of {r['W']} applicable learning week(s) completed"),
        ):
            rec = approved.get(f"{key}::{subject}")
            out.append({
                "award_key": key, "award": INDIVIDUAL_AWARDS[key]["name"],
                "reward": INDIVIDUAL_AWARDS[key]["reward"], "scope": "individual",
                "subject_id": subject, "subject": emp["full_name"],
                "custom_employee_id": emp.get("custom_employee_id") or emp.get("emp_id"),
                "team": emp.get("team"), "month": month,
                "eligible": eligible, "evidence": evidence, "review_note": note,
                "individual_recognition": r["recognition"]["individual_recognition"],
                "approved": bool(rec), "approval": rec,
            })
    return out


async def _recovery_candidates(month: str) -> list:
    """Unsafe recognition (<= 0) recovering to >= 12 within 60 days.

    Only verified V2 recognition history is used — a V1 total is a different
    measure and is never reinterpreted as a recognition score.
    """
    approved = await _approved("individual", month)
    out = []
    rows = await _variable_pay_rows(month, "", "", "")
    current_start = date(int(month[:4]), int(month[5:7]), 1)
    for r in rows:
        emp = r["employee"]
        now_rec = r["recognition"]["individual_recognition"]
        if now_rec < RECOVERY_TARGET:
            continue
        prior_months = [m for m in _month_range(_month_add(month, -1), 2) if v2.is_v2(m)]
        unsafe_prior, review = None, None
        for m in prior_months:
            snap = await db.brsf_v2_results.find_one({"employee_id": emp["id"], "month": m},
                                                     {"_id": 0, "result": 1})
            if snap and snap.get("result"):
                prev = snap["result"]["recognition"]["individual_recognition"]
            else:
                prev_emp = next((e for e in await eligible_employees(m) if e["id"] == emp["id"]), None)
                prev = (await compute_v2(prev_emp, m))["recognition"]["individual_recognition"] \
                    if prev_emp else None
            if prev is None:
                continue
            if prev <= 0:
                unsafe_prior = {"month": m, "recognition": prev}
        if not prior_months:
            review = "No V2 recognition history inside the 60-day window — manual review"
        if not unsafe_prior and not review:
            continue
        days = (current_start - date(int((unsafe_prior or {}).get("month", month)[:4]),
                                    int((unsafe_prior or {}).get("month", month)[5:7]), 1)).days \
            if unsafe_prior else None
        rec = approved.get(f"recovery::{emp['id']}")
        out.append({
            "award_key": "recovery", "award": INDIVIDUAL_AWARDS["recovery"]["name"],
            "reward": INDIVIDUAL_AWARDS["recovery"]["reward"], "scope": "individual",
            "subject_id": emp["id"], "subject": emp["full_name"],
            "custom_employee_id": emp.get("custom_employee_id") or emp.get("emp_id"),
            "team": emp.get("team"), "month": month,
            "eligible": bool(unsafe_prior) and (days or 0) <= RECOVERY_WINDOW_DAYS,
            "evidence": (f"{unsafe_prior['month']} recognition {unsafe_prior['recognition']} → "
                         f"{month} recognition {now_rec}" if unsafe_prior
                         else f"{month} recognition {now_rec}"),
            "review_note": review, "individual_recognition": now_rec,
            "approved": bool(rec), "approval": rec,
        })
    return out


# ------------------------------------------------------------------- team
async def _team_candidates(month: str) -> list:
    rows = await _variable_pay_rows(month, "", "", "")
    approved = await _approved("team", month)
    teams: dict = {}
    for r in rows:
        t = r["employee"].get("team") or "Unassigned"
        teams.setdefault(t, []).append(r)
    averages = {t: v2.team_average([x["recognition"]["team_contribution"] for x in m])
                for t, m in teams.items()}
    best = max((v for v in averages.values() if v is not None), default=None)
    out = []

    for t, members in sorted(teams.items()):
        avg = averages[t]
        rec = approved.get(f"team_excellence::{t}")
        out.append({
            "award_key": "team_excellence", "award": TEAM_AWARDS["team_excellence"]["name"],
            "reward": TEAM_AWARDS["team_excellence"]["reward"], "scope": "team",
            "subject_id": t, "subject": t, "month": month, "period": month,
            "eligible": avg is not None and best is not None and avg == best,
            "tied": sum(1 for v in averages.values() if v is not None and v == best) > 1,
            "evidence": f"Team average {avg if avg is not None else 'not available'} "
                        f"from {len(members)} eligible member(s)",
            "review_note": None if avg is not None else "No eligible member with a score — review",
            "approved": bool(rec), "approval": rec,
        })

    # Research Cohesion — no unsafe flag anywhere in the quarter
    quarter = [m for m in _quarter_months(month) if v2.is_v2(m) and m <= month]
    for t, members in sorted(teams.items()):
        flags, missing = 0, []
        for m in quarter:
            for r in (rows if m == month else await _variable_pay_rows(m, "", t, "")):
                if (r["employee"].get("team") or "Unassigned") != t:
                    continue
                flags += len(r["unsafe_flags"])
        if len(quarter) < 3:
            missing.append(f"Quarter not complete ({len(quarter)} of 3 V2 month(s) available)")
        rec = approved.get(f"research_cohesion::{t}")
        out.append({
            "award_key": "research_cohesion", "award": TEAM_AWARDS["research_cohesion"]["name"],
            "reward": TEAM_AWARDS["research_cohesion"]["reward"], "scope": "team",
            "subject_id": t, "subject": t, "month": month,
            "period": f"{quarter[0]} → {quarter[-1]}" if quarter else month,
            "eligible": flags == 0 and len(quarter) == 3,
            "evidence": f"{flags} Unsafe Flag(s) across {', '.join(quarter) or 'no V2 month'}",
            "review_note": "; ".join(missing) or None,
            "approved": bool(rec), "approval": rec,
        })

    # Research Exposure — six-month elite average
    months = [m for m in _month_range(month, EXPOSURE_MONTHS) if v2.is_v2(m)]
    for t in sorted(teams):
        values, gaps = [], []
        for m in months:
            mrows = rows if m == month else await _variable_pay_rows(m, "", t, "")
            vals = [r["recognition"]["team_contribution"] for r in mrows
                    if (r["employee"].get("team") or "Unassigned") == t]
            avg = v2.team_average(vals)
            if avg is None:
                gaps.append(m)
            else:
                values.append(avg)
        if len(months) < EXPOSURE_MONTHS:
            gaps.append(f"only {len(months)} V2 month(s) available")
        overall = round(sum(values) / len(values), 2) if values else None
        rec = approved.get(f"research_exposure::{t}")
        out.append({
            "award_key": "research_exposure", "award": TEAM_AWARDS["research_exposure"]["name"],
            "reward": TEAM_AWARDS["research_exposure"]["reward"], "scope": "team",
            "subject_id": t, "subject": t, "month": month,
            "period": f"{months[0]} → {months[-1]}" if months else month,
            "eligible": bool(overall is not None and overall >= EXPOSURE_MIN_AVERAGE and not gaps),
            "evidence": f"Six-month average {overall if overall is not None else 'not available'}",
            "review_note": ("Incomplete history: " + ", ".join(gaps)) if gaps else None,
            "approved": bool(rec), "approval": rec,
        })

    # Manual-only team awards
    for key in ("collaboration", "research_publish"):
        for t in sorted(teams):
            rec = approved.get(f"{key}::{t}")
            out.append({
                "award_key": key, "award": TEAM_AWARDS[key]["name"],
                "reward": TEAM_AWARDS[key]["reward"], "scope": "team",
                "subject_id": t, "subject": t, "month": month, "period": month,
                "eligible": False, "evidence": "Manual verification required",
                "review_note": TEAM_AWARDS[key]["criteria"],
                "approved": bool(rec), "approval": rec,
            })
    return out


@api_router.get("/brsf/v2/awards")
async def list_awards(month: str, current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    _require_v2(month)
    individual = await _individual_candidates(month) + await _recovery_candidates(month)
    team = await _team_candidates(month)
    return {
        "month": month, "catalogue": {"individual": INDIVIDUAL_AWARDS, "team": TEAM_AWARDS},
        "individual": individual, "team": team,
        "summary": {
            "individual_eligible": sum(1 for r in individual if r["eligible"]),
            "individual_approved": sum(1 for r in individual if r["approved"]),
            "team_eligible": sum(1 for r in team if r["eligible"]),
            "team_approved": sum(1 for r in team if r["approved"]),
            "needs_review": sum(1 for r in individual + team if r["review_note"]),
        },
        "note": "Approval records the award only. No voucher, payment or payroll entry is created.",
    }


@api_router.post("/brsf/v2/awards/approve")
async def approve_award(payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    month = str(payload.get("month") or "")
    _require_v2(month)
    scope = str(payload.get("scope") or "")
    key = str(payload.get("award_key") or "")
    subject_id = str(payload.get("subject_id") or "")
    catalogue = INDIVIDUAL_AWARDS if scope == "individual" else TEAM_AWARDS
    if key not in catalogue or not subject_id:
        raise HTTPException(status_code=400, detail="A valid award and subject are required")
    note = (payload.get("note") or "").strip()
    amount = payload.get("amount")
    if catalogue[key]["amount"] is None:
        if amount in (None, "", 0):
            raise HTTPException(status_code=400,
                                detail="This award needs the management-approved amount")
        try:
            amount = round(float(amount), 2)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="The approved amount must be a number")
    else:
        amount = catalogue[key]["amount"]
    existing = await db.brsf_v2_awards.find_one(
        {"scope": scope, "award_key": key, "subject_id": subject_id, "month": month}, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400,
                            detail=f"{catalogue[key]['name']} is already approved for this "
                                   f"{'employee' if scope == 'individual' else 'team'} in {month}")
    now = get_ist_now().isoformat()
    by = current_user.get("full_name") or current_user.get("username")
    doc = {"id": str(uuid.uuid4()), "scope": scope, "award_key": key,
           "award": catalogue[key]["name"], "reward": catalogue[key]["reward"],
           "subject_id": subject_id, "subject": payload.get("subject") or subject_id,
           "month": month, "period": payload.get("period") or month, "amount": amount,
           "evidence": payload.get("evidence"), "note": note or None,
           "eligible_at_approval": bool(payload.get("eligible")),
           "approved_by": by, "approved_by_id": current_user.get("id"), "approved_at": now}
    await db.brsf_v2_awards.insert_one(doc.copy())
    return {"success": True, "award": doc,
            "message": f"{catalogue[key]['name']} approved for {doc['subject']} ({month})."}


@api_router.get("/brsf/v2/awards/history")
async def award_history(month: str = "", scope: str = "", subject_id: str = "",
                        current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    q: dict = {}
    if month:
        q["month"] = month
    if scope:
        q["scope"] = scope
    if subject_id:
        q["subject_id"] = subject_id
    rows = await db.brsf_v2_awards.find(q, {"_id": 0}).sort("approved_at", -1).to_list(500)
    return {"history": rows, "total": len(rows)}


# ------------------------------------------------- Unsafe Flag escalation
@api_router.get("/brsf/v2/alerts")
async def unsafe_alerts(month: str, current_user: dict = Depends(get_current_user)):
    """Unsafe Flag thresholds reached by the selected month. Detection and
    notification only — no letter, deactivation, payroll change or extra star."""
    _require_star_admin(current_user)
    _require_v2(month)
    window = [m for m in _month_range(month, 4) if v2.is_v2(m)]
    per_employee: dict = {}
    for m in window:
        for r in await _variable_pay_rows(m, "", "", ""):
            emp = r["employee"]
            bucket = per_employee.setdefault(emp["id"], {"employee": emp, "events": []})
            for code in r["unsafe_flags"]:
                bucket["events"].append({"month": m, "code": code,
                                         "criteria": next(d["name"] for d in r["deductions"]
                                                          if d["code"] == code)})
    acknowledged = {f"{a['employee_id']}::{a['rule']}::{a['month']}": a
                    for a in await db.brsf_v2_alerts.find({"month": month}, {"_id": 0}).to_list(500)}
    alerts = []
    for emp_id, bucket in per_employee.items():
        for rule in ESCALATIONS:
            months = [m for m in window[-rule["months"]:]]
            events = [e for e in bucket["events"] if e["month"] in months]
            if len(events) < rule["flags"]:
                continue
            ack = acknowledged.get(f"{emp_id}::{rule['key']}::{month}")
            alerts.append({
                "employee_id": emp_id, "employee": bucket["employee"]["full_name"],
                "custom_employee_id": bucket["employee"].get("custom_employee_id")
                or bucket["employee"].get("emp_id"),
                "team": bucket["employee"].get("team"), "month": month,
                "rule": rule["key"], "threshold": f"{rule['flags']} Unsafe Flags in "
                                                  f"{rule['months']} month(s)",
                "action": rule["action"], "flag_count": len(events),
                "window": f"{months[0]} → {months[-1]}", "events": events,
                "acknowledged": bool(ack), "acknowledgement": ack,
            })
    return {"month": month, "alerts": alerts, "total": len(alerts),
            "note": "Human review decides any disciplinary action. Nothing is applied "
                    "automatically and no additional star is deducted for an escalation."}


@api_router.post("/brsf/v2/alerts/acknowledge")
async def acknowledge_alert(payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    month = str(payload.get("month") or "")
    _require_v2(month)
    employee_id = str(payload.get("employee_id") or "")
    rule = str(payload.get("rule") or "")
    if not employee_id or rule not in {r["key"] for r in ESCALATIONS}:
        raise HTTPException(status_code=400, detail="A valid employee and escalation are required")
    now = get_ist_now().isoformat()
    by = current_user.get("full_name") or current_user.get("username")
    existing = await db.brsf_v2_alerts.find_one(
        {"employee_id": employee_id, "rule": rule, "month": month}, {"_id": 0})
    if existing:
        return {"success": True, "already": True, "acknowledgement": existing}
    doc = {"id": str(uuid.uuid4()), "employee_id": employee_id, "rule": rule, "month": month,
           "action_taken": (payload.get("action_taken") or "").strip() or None,
           "note": (payload.get("note") or "").strip() or None,
           "acknowledged_by": by, "acknowledged_by_id": current_user.get("id"),
           "acknowledged_at": now}
    await db.brsf_v2_alerts.insert_one(doc.copy())
    return {"success": True, "acknowledgement": doc}


# ----------------------------------------------------------- No Show review
@api_router.get("/brsf/v2/no-show")
async def no_show_review(month: str, current_user: dict = Depends(get_current_user)):
    """Possible No Show dates detected at 11:00 IST, with their review state."""
    _require_star_admin(current_user)
    _require_v2(month)
    decided = {f"{d['employee_id']}::{d['date']}": d
               for d in await db.brsf_v2_noshow.find({"month": month}, {"_id": 0}).to_list(1000)}
    rows = []
    for e in await eligible_employees(month):
        for c in await v2leave.no_show_candidates(e, month):
            key = f"{e['id']}::{c['date']}"
            d = decided.get(key)
            rows.append({**c, "employee": e.get("full_name"),
                         "custom_employee_id": e.get("custom_employee_id") or e.get("emp_id"),
                         "team": e.get("team"), "month": month,
                         "decision": (d or {}).get("decision"), "decided_by": (d or {}).get("decided_by"),
                         "decided_at": (d or {}).get("decided_at"), "note": (d or {}).get("note")})
    return {"month": month, "rows": rows, "total": len(rows),
            "pending": sum(1 for r in rows if not r["decision"]),
            "note": "A deduction is applied only after HR verifies that the employee was "
                    "genuinely unreachable."}


@api_router.post("/brsf/v2/no-show/verify")
async def verify_no_show(payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
    """HR decision on one detected date. 'unreachable' records the -3 No Show
    instance on the existing N07 criterion; 'reachable' records the clearance."""
    _require_star_admin(current_user)
    month = str(payload.get("month") or "")
    _require_v2(month)
    employee_id = str(payload.get("employee_id") or "")
    day = str(payload.get("date") or "")[:10]
    decision = str(payload.get("decision") or "").lower()
    if decision not in ("unreachable", "reachable"):
        raise HTTPException(status_code=400,
                            detail="Decision must be 'unreachable' (apply -3) or 'reachable' (clear)")
    if not employee_id or len(day) != 10:
        raise HTTPException(status_code=400, detail="A valid employee and date are required")
    _require_completed_month(month)
    if await month_lock(month):
        raise HTTPException(status_code=400, detail=f"{month} is finalized and cannot be changed")
    existing = await db.brsf_v2_noshow.find_one(
        {"employee_id": employee_id, "date": day, "month": month}, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400,
                            detail=f"This date was already verified as '{existing['decision']}'")
    emp = next((e for e in await eligible_employees(month) if e["id"] == employee_id), None)
    if not emp:
        raise HTTPException(status_code=400, detail="Employee is not eligible in this month")

    now = get_ist_now().isoformat()
    by = current_user.get("full_name") or current_user.get("username")
    instance_id = None
    if decision == "unreachable":
        year, mon = int(month[:4]), int(month[5:7])
        line = await db.brsf_star_lines.find_one(
            {"employee_id": employee_id, "year": year, "month": mon, "code": "N07"}, {"_id": 0})
        if not line:
            await sync_lines(emp, month)
            line = await db.brsf_star_lines.find_one(
                {"employee_id": employee_id, "year": year, "month": mon, "code": "N07"}, {"_id": 0})
        instance_id = str(uuid.uuid4())
        line.setdefault("instances", []).append({
            "id": instance_id, "date": day, "value": NO_SHOW_STARS,
            "note": (payload.get("note") or "").strip()
                    or "Verified No Show / Unreachable (11:00 AM check)",
            "source": "v2_no_show_verification", "added_by": by, "added_at": now})
        prev = line.get("final_value")
        line = await _save_line(line)
        await _audit(current_user, line, prev, line["final_value"],
                     f"Verified No Show on {day}", "no_show_verified")

    doc = {"id": str(uuid.uuid4()), "employee_id": employee_id, "month": month, "date": day,
           "decision": decision, "instance_id": instance_id,
           "note": (payload.get("note") or "").strip() or None,
           "decided_by": by, "decided_by_id": current_user.get("id"), "decided_at": now}
    await db.brsf_v2_noshow.insert_one(doc.copy())
    return {"success": True, "decision": doc,
            "message": (f"No Show verified for {day} — -3 recorded under N07."
                        if decision == "unreachable"
                        else f"{day} cleared — no deduction applied.")}


async def ensure_awards_indexes():
    await db.brsf_v2_awards.create_index(
        [("scope", 1), ("award_key", 1), ("subject_id", 1), ("month", 1)],
        unique=True, name="brsf_v2_award_unique")
    await db.brsf_v2_alerts.create_index([("employee_id", 1), ("rule", 1), ("month", 1)],
                                         unique=True, name="brsf_v2_alert_unique")
    await db.brsf_v2_noshow.create_index([("employee_id", 1), ("date", 1), ("month", 1)],
                                         unique=True, name="brsf_v2_noshow_unique")
