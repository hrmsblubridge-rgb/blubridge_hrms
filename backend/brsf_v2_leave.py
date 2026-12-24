"""BRSF V2 — leave timing, validity, proof and No Show evaluation (V2 months only).

Reads the SAME Leave / Attendance / Late Request data as V1 and the existing
`leave_validity` field of the Leave Module. Nothing here writes to the Leave
Module and no second validity field is introduced. V1's own calculation
(`brsf_stars.compute_system_values`) is untouched — this module produces the
V2 findings that the V2 derived layer applies instead, for reward months from
2026-10 onwards.

Rules (Asia/Kolkata, submission timestamp vs the actual leave date):
  Planned leave                 at least 4 days in advance
  Sick / Emergency Full Day     before 09:00 (09:00 sharp is NOT before)
  Sick / Emergency First Half   before 09:00
  Second Half sick/emergency    exempt from the timing deduction when the
                                employee actually punched in during the first
                                half and applied on the same calendar date
  Emergency proof               within 24 hours, else N02 -2
  Sick leave longer than 2 days doctor's certificate, else N05 -3
  No Show                       detected at 11:00, HR verification required
"""
from datetime import date, datetime, timedelta
from typing import Optional

from server import db
from brsf_stars import _clock_minutes, _iso, _ist_naive, _is_type, _month_bounds, _parse_iso

SICK_EMERGENCY_CUTOFF = 9 * 60          # 09:00 IST
PLANNED_ADVANCE_DAYS = 4
FIRST_HALF_LATEST_PUNCH = 14 * 60       # a punch up to 14:00 is a first-half login
NO_SHOW_CHECK = 11 * 60                 # 11:00 IST
REPORTING_TIME = 10 * 60 + 30           # 10:30 IST
EMERGENCY_PROOF_HOURS = 24
DOCTOR_NOTE_MIN_DAYS = 3                # "exceeding two days"

VALID = "valid"
INVALID = "invalid"


def _validity(lv: dict) -> Optional[str]:
    v = (lv.get("leave_validity") or "").strip().lower() or None
    if not v:
        return None
    if "invalid" in v:
        return INVALID
    if "valid" in v:
        return VALID
    return None


def _applied(lv: dict) -> Optional[datetime]:
    """Earliest HRMS submission timestamp in IST."""
    stamps = [lv.get("created_at"), (lv.get("extra_data") or {}).get("applied_at")]
    found = [d for d in (_ist_naive(s) for s in stamps if s) if d]
    return min(found) if found else None


def _leave_days(lv: dict) -> int:
    s, e = lv.get("_start"), lv.get("_end")
    if not s or not e:
        return 1
    days = (e - s).days + 1
    if (lv.get("leave_split") or "Full Day") in ("First Half", "Second Half") and days == 1:
        return 1
    return days


def _deadline(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time()) + timedelta(minutes=SICK_EMERGENCY_CUTOFF)


async def _first_half_punch(employee_id: str, day: date) -> Optional[int]:
    """Minutes of the first punch of the day when it falls in the first half."""
    best = None
    async for a in db.attendance.find(
        {"employee_id": employee_id, "date": day.strftime("%d-%m-%Y")},
        {"_id": 0, "check_in": 1, "check_in_24h": 1},
    ):
        mins = _clock_minutes(a)
        if mins is not None:
            best = mins if best is None else min(best, mins)
    if best is None or best > FIRST_HALF_LATEST_PUNCH:
        return None
    return best


async def _leaves_in_window(employee_id: str, win_start: date, m_end: date) -> list:
    leaves = []
    async for lv in db.leaves.find(
        {"employee_id": employee_id, "status": "approved"},
        {"_id": 0, "id": 1, "leave_type": 1, "leave_split": 1, "start_date": 1, "end_date": 1,
         "created_at": 1, "extra_data": 1, "supporting_document_url": 1, "reason": 1,
         "leave_validity": 1, "lop_remark": 1, "is_lop": 1, "status": 1},
    ):
        s = _parse_iso(lv.get("start_date"))
        e = _parse_iso(lv.get("end_date") or lv.get("start_date"))
        if s and e and not (e < win_start or s > m_end):
            lv["_start"], lv["_end"] = s, e
            leaves.append(lv)
    leaves.sort(key=lambda x: x["_start"])
    return leaves


async def _timing_finding(employee_id: str, lv: dict) -> dict:
    """N01 timing evaluation for one leave record (V2 rules)."""
    split = lv.get("leave_split") or "Full Day"
    applied = _applied(lv)
    sick, emergency = _is_type(lv, "sick"), _is_type(lv, "emergency")
    planned = _is_type(lv, "preplan") or _is_type(lv, "planned")
    has_rule = sick or emergency or planned
    out = {"timing_valid": True, "has_rule": has_rule, "exempt": None, "note": "",
           "review": None, "applied_at_ist": applied.isoformat() if applied else None}

    if not has_rule:
        out["note"] = f"No V2 timing rule for {lv.get('leave_type')} leave"
        return out
    if not applied:
        out.update(timing_valid=False, note="No HRMS application record",
                   review="No submission timestamp — HR review required")
        return out

    if planned:
        advance = (lv["_start"] - applied.date()).days
        if advance < PLANNED_ADVANCE_DAYS:
            out.update(timing_valid=False,
                       note=f"Applied only {advance} day(s) in advance ({PLANNED_ADVANCE_DAYS} required)")
        else:
            out["note"] = f"Applied {advance} day(s) in advance"
        return out

    if split == "Second Half":
        punch = await _first_half_punch(employee_id, lv["_start"])
        if punch is not None and applied.date() == lv["_start"]:
            out["exempt"] = ("Second half leave after a first-half login "
                             f"(punch {punch // 60:02d}:{punch % 60:02d}) — timing deduction waived")
            out["note"] = out["exempt"]
            return out
        if punch is None:
            out["review"] = "No qualifying first-half punch — second-half exemption not granted"

    deadline = _deadline(lv["_start"])
    if applied >= deadline:
        out.update(timing_valid=False,
                   note=f"Applied {applied.strftime('%d-%m-%Y %H:%M')} IST — not before 09:00 AM on "
                        f"{lv['_start'].strftime('%d-%m-%Y')}")
    else:
        out["note"] = f"Applied {applied.strftime('%d-%m-%Y %H:%M')} IST — before 09:00 AM"
    return out


def _n01_value(timing: dict, validity: Optional[str]) -> tuple:
    """Deduct once for the same finding: timing breach and/or verified invalidity."""
    if timing["exempt"]:
        # A generic validity finding that only restates the exempt timing breach
        # must not override the approved exemption.
        if validity == INVALID:
            return -1, f"{timing['exempt']}; Leave Validity is Invalid Leave — reviewed separately", \
                   "Invalid Leave recorded on an exempt second-half leave — confirm the reason"
        return 0, timing["note"], timing.get("review")
    if not timing["timing_valid"]:
        if validity == VALID:
            return 0, f"{timing['note']} but verified as Valid Leave", timing.get("review")
        if validity == INVALID:
            return -1, f"{timing['note']}; Leave Validity is Invalid Leave (counted once)", timing.get("review")
        return -1, f"{timing['note']}; Leave Validity not set", \
               timing.get("review") or "Leave Validity not set for a late submission"
    if validity == INVALID:
        return -1, "Verified as Invalid Leave in the Leave Module", None
    return 0, timing["note"], timing.get("review")


def _proof_within_24h(lv: dict) -> Optional[bool]:
    """True/False when evidence exists, None when it cannot be established."""
    doc = lv.get("supporting_document_url")
    reason = (lv.get("reason") or "").strip()
    if not doc and not reason:
        return False
    if doc:
        uploaded = _ist_naive((lv.get("extra_data") or {}).get("document_uploaded_at"))
        applied = _applied(lv)
        if uploaded:
            ref = applied or _deadline(lv["_start"])
            return (uploaded - ref) <= timedelta(hours=EMERGENCY_PROOF_HOURS)
        return True
    return True


async def leave_findings(employee: dict, month: str) -> dict:
    """V2 N01 / N02 / N05 findings for one employee and reward month."""
    m_start, m_end = _month_bounds(month)
    conf = _parse_iso(employee.get("confirmation_date"))
    win_start = max(m_start, conf) if conf else m_start
    if win_start > m_end:
        return {"n01": [], "n02": [], "n05": [], "review": []}

    leaves = await _leaves_in_window(employee["id"], win_start, m_end)
    n01, n02, n05, review = [], [], [], []
    emergency_proof_penalised = set()

    for lv in leaves:
        validity = _validity(lv)
        timing = await _timing_finding(employee["id"], lv)
        value, reason, note = _n01_value(timing, validity)
        if note:
            review.append(f"{lv.get('leave_type')} {lv.get('start_date')}: {note}")
        n01.append({
            "key": f"leave:{lv['id']}", "leave_id": lv["id"], "date": lv["start_date"],
            "end_date": lv.get("end_date") or lv["start_date"], "leave_type": lv.get("leave_type"),
            "split": lv.get("leave_split") or "Full Day", "applied_at": timing["applied_at_ist"],
            "leave_validity": validity, "timing_valid": timing["timing_valid"],
            "exemption": timing["exempt"], "has_rule": timing["has_rule"],
            "applicable": True, "reason": reason, "value": value,
        })

        if _is_type(lv, "emergency"):
            proof = _proof_within_24h(lv)
            if proof is False and validity != VALID:
                emergency_proof_penalised.add(lv["id"])
                n02.append({
                    "key": f"leave:{lv['id']}", "leave_id": lv["id"], "date": lv["start_date"],
                    "split": lv.get("leave_split") or "Full Day", "applicable": True,
                    "reason": "No proof or justification provided within 24 hours", "value": -2,
                })
            elif proof is None:
                review.append(f"Emergency leave {lv['start_date']}: proof timing cannot be established")

        if _is_type(lv, "sick") and _leave_days(lv) >= DOCTOR_NOTE_MIN_DAYS:
            if lv["id"] in emergency_proof_penalised:
                continue                               # the same missing proof is counted once
            if lv.get("supporting_document_url"):
                continue
            if validity == VALID:
                continue
            n05.append({
                "key": f"leave:{lv['id']}", "leave_id": lv["id"], "start": lv["start_date"],
                "end": lv.get("end_date") or lv["start_date"], "days": _leave_days(lv),
                "leave_types": [lv.get("leave_type")], "proof_uploaded": False, "applicable": True,
                "reason": f"Sick leave of {_leave_days(lv)} days without a doctor's certificate",
                "value": -3,
            })

    return {"n01": n01, "n02": n02, "n05": n05, "review": review}


async def no_show_candidates(employee: dict, month: str) -> list:
    """Dates with no punch by 11:00 IST, no leave and no notification.

    Detection only — a deduction is applied solely after HR verification.
    """
    from brsf_stars import compute_system_values  # reuse the payroll day statuses
    m_start, m_end = _month_bounds(month)
    conf = _parse_iso(employee.get("confirmation_date"))
    win_start = max(m_start, conf) if conf else m_start
    if win_start > m_end:
        return []
    today = datetime.now().date()
    if m_end > today:
        m_end = today

    system = await compute_system_values(employee, month)
    absent_dates = [c["date"] for c in (system.get("N06", {}).get("children") or [])
                    if c.get("source") == "Attendance" and c.get("leave_type") == "Absent"]
    if not absent_dates:
        return []

    leave_dates = set()
    async for lv in db.leaves.find(
        {"employee_id": employee["id"],
         "status": {"$in": ["pending", "Pending", "approved", "Approved"]},
         "start_date": {"$lte": _iso(m_end)}, "end_date": {"$gte": _iso(win_start)}},
        {"_id": 0, "start_date": 1, "end_date": 1},
    ):
        s = _parse_iso(lv.get("start_date"))
        e = _parse_iso(lv.get("end_date") or lv.get("start_date"))
        if s and e:
            leave_dates.update(_iso(s + timedelta(days=i)) for i in range((e - s).days + 1))
    notified = set()
    async for lr in db.late_requests.find(
        {"employee_id": employee["id"], "date": {"$gte": _iso(win_start), "$lte": _iso(m_end)}},
        {"_id": 0, "date": 1, "status": 1},
    ):
        if (lr.get("status") or "").lower() != "rejected":
            notified.add(str(lr.get("date"))[:10])

    out = []
    for iso in sorted(absent_dates):
        if iso in leave_dates or iso in notified:
            continue
        punch = await _first_half_punch(employee["id"], _parse_iso(iso))
        if punch is not None:
            continue
        out.append({
            "date": iso, "employee_id": employee["id"],
            "checked_at": f"{NO_SHOW_CHECK // 60:02d}:{NO_SHOW_CHECK % 60:02d} IST",
            "reason": "No attendance punch by 11:00 AM, no leave record and no notification",
        })
    return out
