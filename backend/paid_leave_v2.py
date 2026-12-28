"""Paid Leave Management — monthly period lifecycle, credit uniqueness, repeatable
corrections, freeze, supplemental credits, calendar-year expiry and reporting.

Mounted as a factory router (see server.py) so the existing leave/payroll engines
stay untouched. Collections added (all additive):

  paid_leave_periods   — one doc per (year, month): state, generation summary, freeze
  paid_leave_awards    — one doc per (employee_id, year, month, kind='standard');
                         a unique index is what guarantees "one credit per month"
  paid_leave_exports   — server-issued export manifests (reference + revision)
  paid_leave_receipts  — import receipts, so an identical replay is a no-op

The running balance stays on employees.available_paid_leave and every change keeps
flowing through the existing paid_leave_history ledger.
"""
from __future__ import annotations

import calendar
import hashlib
import io
import os
import uuid
from datetime import date, datetime
from typing import Optional

import openpyxl
from fastapi import APIRouter, Body, Depends, File as FastAPIFile, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

NOT_GENERATED = "not_generated"
GENERATING = "generating"
OPEN = "open"
FROZEN = "frozen"
LEGACY_CLOSED = "legacy_closed"

STATE_LABEL = {
    NOT_GENERATED: "Not generated",
    GENERATING: "Generating",
    OPEN: "Generated — Open for Corrections",
    FROZEN: "Corrections frozen",
    LEGACY_CLOSED: "Closed historical period (view only)",
}

LEGACY_CLOSED_MESSAGE = ("Closed historical period — generation and correction uploads are not "
                         "available. Viewing and download remain available; any change needs a "
                         "reviewed adjustment.")

FROZEN_MESSAGE = ("Corrections frozen — monthly generation and correction uploads are locked. "
                  "Newly confirmed eligible employees may still receive their standard monthly "
                  "credit. Normal leave processing continues.")

# ---- rollback write-pause switch (deployment-level, not an everyday admin control)
# Set PAID_LEAVE_WRITES_PAUSED=1 in the backend environment and restart the backend.
# It pauses only the paid-leave *entitlement* write paths: monthly generation,
# newly-confirmed supplemental credits, award reconciliation recovery, correction
# imports, freeze and lazy calendar-year expiry. Ordinary leave processing
# (apply / reserve / approve / reject / cancel / edit) is deliberately untouched.
PAUSE_ENV = "PAID_LEAVE_WRITES_PAUSED"
PAUSE_MESSAGE = ("Paid-leave entitlement changes are paused for maintenance. Leave application, "
                 "approval, rejection and cancellation continue as normal. Nothing has been lost — "
                 "balances, awards and history are intact.")


def writes_paused() -> bool:
    return str(os.environ.get(PAUSE_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


def _assert_not_paused():
    if writes_paused():
        raise HTTPException(status_code=503, detail=PAUSE_MESSAGE)


STANDARD_CREDIT = 1.0
# A generation marked in_progress for longer than this is treated as stalled and may be
# recovered by running Generate again (the award index keeps it single-credit).
STALLED_RUN_SECONDS = 900
# Canonical award kind. Every standard monthly credit — main generation, the
# newly-confirmed action and migrated legacy credits — uses this one value, so the
# unique index covers them all; how it was issued is kept in `source`.
AWARD_KIND = "standard"
# An award row younger than this may still belong to an operation that is in flight,
# so recovery leaves it alone; anything older is treated as interrupted.
RECOVERY_GRACE_SECONDS = 120
PREVIOUS_MONTH_ACTION = "PREVIOUS_MONTH_CREDIT"
CREDIT_ACTIONS = ("MONTHLY_GENERATION", "SUPPLEMENTAL_CREDIT", PREVIOUS_MONTH_ACTION)
# Award sources. The award identity (employee_id, year, month, kind=standard) is
# shared by all of them; only the source differs.
SOURCE_LABEL = {"generate": "Monthly generation (manual)", "automatic": "Monthly generation (automatic)",
                "supplemental": "Newly confirmed — supplemental credit",
                "catchup": "Missed first eligible month — same-year catch-up",
                "legacy_migration": "Migrated legacy credit"}
RETURN_ACTIONS = ("PAID_LEAVE_REJECTED", "PAID_LEAVE_CANCELLED", "PAID_LEAVE_RELEASED")
RESERVE_ACTIONS = ("PAID_LEAVE_RESERVED", "PAID_LEAVE_ADVANCE_RESERVED")

EXPORT_HEADERS = ["Employee ID", "Employee Name", "Department", "Team", "Year", "Month",
                  "Opening Balance", "Standard Credit", "Supplemental Credit", "Corrections",
                  "Used (Approved)", "Reserved (Pending)", "Available Paid Leave"]
EDITABLE_COL = len(EXPORT_HEADERS)  # last column — the only editable one

D: dict = {}  # injected dependencies


def _db():
    return D["db"]


def _now():
    return D["get_ist_now"]()


def _today() -> date:
    return _now().date()


def _month_label(y: int, m: int) -> str:
    return f"{calendar.month_name[int(m)]} {int(y)}"


def _month_last_day(y: int, m: int) -> date:
    return date(int(y), int(m), calendar.monthrange(int(y), int(m))[1])


def _round(v) -> float:
    return round(float(v or 0.0), 1)


def _check_month(y: int, m: int):
    if not (1 <= int(m) <= 12):
        raise HTTPException(status_code=400, detail="Invalid month")
    if not (2000 <= int(y) <= 2100):
        raise HTTPException(status_code=400, detail="Invalid year")


# --------------------------------------------------------------------------
# Eligibility for a given entitlement month
# --------------------------------------------------------------------------
async def eligible_employees(y: int, m: int) -> tuple[list, list]:
    """(eligible, ineligible_with_reason) for the given entitlement month.

    The confirmation date is measured against the earlier of today and the month's
    last day, so a future confirmation never qualifies early and a past month is
    evaluated as it stood then.
    """
    ref = min(_today(), _month_last_day(y, m))
    rows = await _db().employees.find({"is_deleted": {"$ne": True}}, {"_id": 0}).to_list(5000)
    ok_rows, bad_rows = [], []
    for e in rows:
        if (e.get("employee_status") or "") != D["ACTIVE_STATUS"]:
            bad_rows.append((e, "Employee is not Active"))
            continue
        ok, reason = D["is_confirmed_fulltime"](e, ref)
        (ok_rows if ok else bad_rows).append(e if ok else (e, reason))
    return ok_rows, bad_rows


async def _awarded_ids(y: int, m: int) -> set:
    rows = await _db().paid_leave_awards.find(
        {"year": int(y), "month": int(m), "kind": AWARD_KIND}, {"_id": 0, "employee_id": 1}).to_list(10000)
    ids = {r["employee_id"] for r in rows}
    period = await get_period(y, m)
    if period.get("legacy"):
        # A month credited by the legacy flow has no award rows. Its ledger is the
        # record of who was credited, so the supplemental action can never re-credit
        # an employee the legacy run already paid.
        legacy_rows = await _db().paid_leave_history.find(
            {"year": int(y), "month": int(m),
             "action_type": {"$in": list(CREDIT_ACTIONS) + ["IMPORT"]}},
            {"_id": 0, "employee_id": 1}).to_list(20000)
        ids |= {r["employee_id"] for r in legacy_rows}
    return ids


async def missing_credit_employees(y: int, m: int) -> list:
    """Employees ready for the standard credit (evidence is explicit, never assumed)."""
    ready, _review = await credit_review(y, m)
    return ready


async def credit_review(y: int, m: int) -> tuple[list, list]:
    """Classify eligible employees into (ready_to_credit, needs_review).

    Every row carries the evidence used: the stable employee id, the effective
    confirmation date, the month eligibility decision and the standard-award lookup
    (new award row or legacy ledger row). Ambiguous legacy evidence is never read as
    permission to credit — it is returned for review instead.
    """
    eligible, _ = await eligible_employees(y, m)
    period = await get_period(y, m)
    awards = {r["employee_id"]: r for r in await _db().paid_leave_awards.find(
        {"year": int(y), "month": int(m), "kind": AWARD_KIND}, {"_id": 0}).to_list(20000)}
    legacy_ledger = {}
    if period.get("legacy") or period.get("migrated_from"):
        for r in await _db().paid_leave_history.find(
                {"year": int(y), "month": int(m),
                 "action_type": {"$in": list(CREDIT_ACTIONS) + ["IMPORT"]}},
                {"_id": 0, "employee_id": 1, "action_type": 1, "changed_at": 1}).to_list(20000):
            legacy_ledger.setdefault(r["employee_id"], r)
    ref = min(_today(), _month_last_day(y, m))
    backfill_pending = bool(legacy_ledger) and not awards
    ready, review = [], []
    for e in eligible:
        base = {
            "employee_id": e["id"],
            "emp_code": D["emp_display_id"](e),
            "emp_name": e.get("full_name"),
            "team": e.get("team"),
            "department": e.get("department"),
            "employment_type": e.get("employment_type"),
            "employee_status": e.get("employee_status"),
            "confirmation_date": e.get("confirmation_date"),
            "eligibility_reference_date": ref.isoformat(),
            "month_eligibility": f"Active, confirmed Full-time on or before {ref.isoformat()}",
            "award_lookup": "none",
        }
        if e["id"] in awards:
            base["award_lookup"] = f"standard award already recorded ({awards[e['id']].get('source')})"
            continue  # already credited — not offered at all
        if e["id"] in legacy_ledger:
            base["award_lookup"] = (f"legacy ledger credit on "
                                    f"{str(legacy_ledger[e['id']].get('changed_at'))[:10]}")
            continue
        if period.get("state") == LEGACY_CLOSED:
            base["reason"] = ("Closed historical period — a missing credit here needs a reviewed "
                              "adjustment, not an automatic credit")
            review.append(base)
            continue
        if backfill_pending:
            base["reason"] = ("Legacy award backfill has not run for this period, so the absence of "
                              "an award row is not evidence that this employee was never credited")
            review.append(base)
            continue
        base["reason"] = (f"No standard award for {_month_label(y, m)} and eligible on "
                          f"{ref.isoformat()} — ready for the standard +1")
        ready.append(base | {"employee": e})
    return ready, review


async def reconcile_awards(y: int, m: int, current_user: dict = None, controlled: bool = False) -> dict:
    """Complete any credit whose award row exists without its balance/ledger effect.

    `controlled=True` is the authorised maintenance recovery path: it runs even while
    ordinary paid-leave writes are paused, and is reachable only from the operator
    script (no HTTP route passes it), so the pause is never bypassed by app traffic.

    An interruption between the three writes leaves the award row as the record of
    intent; this replays the missing part once, so a credit is never lost and never
    duplicated (the award row itself cannot be inserted twice).
    """
    if writes_paused() and not controlled:
        return {"repaired": 0, "employee_ids": [], "paused": True}
    repaired = []
    awards = await _db().paid_leave_awards.find(
        {"year": int(y), "month": int(m), "kind": AWARD_KIND}, {"_id": 0}).to_list(20000)
    for aw in awards:
        if aw.get("source") == "legacy_migration":
            continue  # the legacy run already moved the balance
        try:
            age = (_now() - datetime.fromisoformat(str(aw.get("created_at")))).total_seconds()
        except (TypeError, ValueError):
            age = RECOVERY_GRACE_SECONDS + 1
        if age < RECOVERY_GRACE_SECONDS:
            continue  # a concurrent credit may still be completing this award
        existing = await _db().paid_leave_history.find_one({
            "employee_id": aw["employee_id"], "year": int(y), "month": int(m),
            "action_type": {"$in": list(CREDIT_ACTIONS)}}, {"_id": 1})
        if existing:
            continue
        emp = await _db().employees.find_one({"id": aw["employee_id"]}, {"_id": 0})
        if not emp:
            continue
        await ensure_year_boundary(aw["employee_id"], emp, controlled=controlled)
        emp = await _db().employees.find_one({"id": aw["employee_id"]}, {"_id": 0})
        prev = _round(emp.get("available_paid_leave"))
        await _db().employees.update_one({"id": aw["employee_id"]},
                                         {"$inc": {"available_paid_leave": STANDARD_CREDIT}})
        await D["write_history"](aw["employee_id"], emp.get("full_name"), prev,
                                 prev + STANDARD_CREDIT,
                                 "MONTHLY_GENERATION" if aw.get("source") == "generate"
                                 else "SUPPLEMENTAL_CREDIT", current_user,
                                 month=int(m), year=int(y),
                                 note=f"Recovered interrupted credit for {_month_label(y, m)} "
                                      f"(award {aw['id']})")
        repaired.append(aw["employee_id"])
    return {"repaired": len(repaired), "employee_ids": repaired}


# --------------------------------------------------------------------------
# Period state
# --------------------------------------------------------------------------
async def get_period(y: int, m: int) -> dict:
    doc = await _db().paid_leave_periods.find_one({"year": int(y), "month": int(m)}, {"_id": 0})
    if doc:
        return doc
    legacy = await _db().paid_leave_generation.find_one({"year": int(y), "month": int(m)}, {"_id": 0})
    if legacy:
        # Only the month the legacy flow is still working on is reviewable. Older
        # legacy periods stay closed for ordinary corrections while remaining fully
        # viewable and downloadable; no administrator Freeze event is invented.
        today = _today()
        is_current = (int(y), int(m)) == (today.year, today.month)
        return {"year": int(y), "month": int(m),
                "state": OPEN if is_current else LEGACY_CLOSED, "legacy": True,
                "generation": {"status": "completed", "credited": legacy.get("count"),
                               "method": legacy.get("method"),
                               "performed_by_name": legacy.get("performed_by_name"),
                               "completed_at": legacy.get("created_at")}}
    return {"year": int(y), "month": int(m), "state": NOT_GENERATED}


async def _period_revision(y: int, m: int) -> int:
    """Monotonic counter covering every financial event recorded for the period:
    credits, supplemental credits, corrections, reservations, returns and freeze.
    Reservations and returns carry no period stamp, so they are matched on the
    date they were recorded."""
    start = f"{int(y):04d}-{int(m):02d}-01"
    nxt = (int(y) + 1, 1) if int(m) == 12 else (int(y), int(m) + 1)
    end = f"{nxt[0]:04d}-{nxt[1]:02d}-01"
    ledger = await _db().paid_leave_history.count_documents({"$or": [
        {"year": int(y), "month": int(m)},
        {"year": None, "changed_at": {"$gte": start, "$lt": end}},
        {"year": {"$exists": False}, "changed_at": {"$gte": start, "$lt": end}},
    ]})
    awards = await _db().paid_leave_awards.count_documents({"year": int(y), "month": int(m)})
    period = await get_period(y, m)
    bumps = len(period.get("corrections") or []) + (1 if period.get("freeze") else 0)
    return int(ledger + awards + bumps)


async def _set_period(y: int, m: int, changes: dict, push: dict = None):
    update = {"$set": {**changes, "year": int(y), "month": int(m),
                       "updated_at": _now().isoformat()}}
    if push:
        update["$push"] = push
    await _db().paid_leave_periods.update_one({"year": int(y), "month": int(m)}, update, upsert=True)


def _stalled_run(period: dict) -> bool:
    """A generation that never finished: either it recorded an unresolved outcome, or
    its in-progress marker is older than the grace window (the process died). Such a
    month must be recoverable — the award index still prevents a second credit."""
    gen = period.get("generation") or {}
    if period.get("state") != GENERATING:
        return False
    if gen.get("status") != "in_progress":
        return True
    started = str(gen.get("started_at") or "")
    try:
        age = (_now() - datetime.fromisoformat(started)).total_seconds()
    except ValueError:
        return True
    return age > STALLED_RUN_SECONDS


def _action_flags(period: dict, y: int, m: int, missing: int) -> dict:
    state = period.get("state", NOT_GENERATED)
    today = _today()
    future = (int(y), int(m)) > (today.year, today.month)
    stalled = _stalled_run(period)
    flags = {
        "can_generate": (state == NOT_GENERATED or stalled) and not future,
        "can_import": state == OPEN,
        "can_freeze": state == OPEN,
        "can_credit_new": state in (OPEN, FROZEN) and missing > 0,
        "can_export": True,
    }
    reasons = {}
    if writes_paused():
        for key in ("can_generate", "can_import", "can_freeze", "can_credit_new"):
            flags[key] = False
            reasons[key] = PAUSE_MESSAGE
        flags["reasons"] = reasons
        return flags
    if future:
        reasons["can_generate"] = f"{_month_label(y, m)} has not started yet."
    elif state == LEGACY_CLOSED:
        for key in ("can_generate", "can_import", "can_freeze", "can_credit_new"):
            reasons[key] = LEGACY_CLOSED_MESSAGE
    elif state == GENERATING:
        reasons["can_generate"] = ("A generation run is still in progress for this month."
                                   if not stalled else
                                   "The previous run did not finish — running Generate again "
                                   "recovers it without duplicating any credit.")
        reasons["can_freeze"] = "Freeze is blocked while a generation run is unresolved."
        reasons["can_import"] = "Corrections are blocked while a generation run is unresolved."
    elif state == OPEN:
        reasons["can_generate"] = f"Paid leave has already been generated for {_month_label(y, m)}."
    elif state == FROZEN:
        reasons["can_generate"] = f"{_month_label(y, m)} is frozen."
        reasons["can_import"] = FROZEN_MESSAGE
        reasons["can_freeze"] = f"{_month_label(y, m)} is already frozen."
    else:
        reasons["can_import"] = "Run the monthly generation before uploading corrections."
        reasons["can_freeze"] = "Run the monthly generation before freezing the month."
    if not flags["can_credit_new"] and state in (OPEN, FROZEN):
        reasons["can_credit_new"] = "No newly confirmed employee is awaiting this month's credit."
    elif not flags["can_credit_new"] and state not in (LEGACY_CLOSED,):
        reasons["can_credit_new"] = "Run the monthly generation first."
    flags["reasons"] = reasons
    return flags


# --------------------------------------------------------------------------
# Calendar-year expiry (idempotent, calendar driven — never admin driven)
# --------------------------------------------------------------------------
async def ensure_year_boundary(employee_id: str, emp: dict = None,
                               controlled: bool = False) -> Optional[dict]:
    """Expire unused POSITIVE entitlement left from an earlier calendar year.

    Runs on the first balance read of the new year for that employee, so expiry
    never waits for an admin action. Negative balances (an advance already
    committed against a new-year month) are preserved. Idempotent: the posted
    year is recorded on the employee and the expiry row is keyed per year.
    """
    if writes_paused() and not controlled:
        return None  # expiry is deferred, not skipped: it posts on the next read after resume
    year = _today().year
    emp = emp or await _db().employees.find_one(
        {"id": employee_id}, {"_id": 0, "id": 1, "full_name": 1, "available_paid_leave": 1,
                              "paid_leave_expiry_year": 1, "paid_leave_advance_month": 1,
                              "paid_leave_advance_used": 1})
    if not emp:
        return None
    marker = emp.get("paid_leave_expiry_year")
    if marker is not None and int(marker or 0) >= year:
        return None
    if marker is None:
        # First touch: only a balance that demonstrably predates this calendar year
        # may expire. Otherwise record the opening snapshot year and expire nothing,
        # so an existing balance is never wiped by simply enabling this check.
        last = await _db().paid_leave_history.find_one(
            {"employee_id": employee_id}, {"_id": 0, "changed_at": 1},
            sort=[("changed_at", -1)])
        last_year = int(str((last or {}).get("changed_at") or "")[:4] or year)
        if last_year >= year:
            await _db().employees.update_one(
                {"id": employee_id}, {"$set": {"paid_leave_expiry_year": year}})
            return None
    balance = _round(emp.get("available_paid_leave"))
    if "paid_leave_advance_month" not in emp:
        emp = {**emp, **(await _db().employees.find_one(
            {"id": employee_id}, {"_id": 0, "paid_leave_advance_month": 1,
                                  "paid_leave_advance_used": 1}) or {})}
    # A commitment already reserved against a month of the NEW year must survive the
    # boundary: the positive carry expires, the commitment is re-established.
    adv_month = str(emp.get("paid_leave_advance_month") or "")
    committed = _round(emp.get("paid_leave_advance_used")) if adv_month[:4] == str(year) else 0.0
    expired = balance if balance > 0 else 0.0
    new_balance = -committed if expired > 0 else balance
    updated = await _db().employees.find_one_and_update(
        {"id": employee_id, "paid_leave_expiry_year": marker},
        {"$set": {"paid_leave_expiry_year": year,
                  **({"available_paid_leave": new_balance} if expired > 0 else {})}},
    )
    if not updated:
        return None  # another request posted it first
    if expired > 0:
        effective = f"{year - 1}-12-31"
        await D["write_history"](employee_id, emp.get("full_name"), balance, new_balance, "EXPIRY", None,
                                 month=12, year=year - 1,
                                 note=f"Unused paid leave expired on 31 December {year - 1} "
                                      f"(effective {effective}, processed {_now().isoformat()})")
        await _db().paid_leave_expiry.update_one(
            {"id": f"{employee_id}-{year - 1}"},
            {"$setOnInsert": {"id": f"{employee_id}-{year - 1}", "employee_id": employee_id,
                              "year": year - 1, "expired": expired,
                              "effective_date": effective,
                              "processed_at": _now().isoformat()}},
            upsert=True)
    return {"expired": expired, "year": year - 1}


# --------------------------------------------------------------------------
# Ledger-driven reporting
# --------------------------------------------------------------------------
def _period_of(row: dict) -> tuple[int, int]:
    """Accounting period of a ledger row: its stamped period, else the recorded date."""
    y, m = row.get("period_year") or row.get("year"), row.get("period_month") or row.get("month")
    if y and m:
        return int(y), int(m)
    when = str(row.get("changed_at") or "")[:10]
    try:
        d = datetime.strptime(when, "%Y-%m-%d").date()
        return d.year, d.month
    except ValueError:
        return 0, 0


def _blank_bucket() -> dict:
    return {"standard_credit": 0.0, "supplemental_credit": 0.0, "corrections": 0.0,
            "used": 0.0, "reserved": 0.0, "returns": 0.0, "expired": 0.0, "other": 0.0,
            "closing": None, "closing_recorded": None, "opening_snapshot": 0.0}


async def _employee_flows(employee_id: str, current_balance: float = None) -> dict:
    """Bucket every ledger row of an employee into its accounting period."""
    rows = await _db().paid_leave_history.find(
        {"employee_id": employee_id}, {"_id": 0}).sort("changed_at", 1).to_list(5000)
    buckets: dict = {}
    for r in rows:
        key = _period_of(r)
        b = buckets.setdefault(key, _blank_bucket())
        amt = _round(r.get("change_amount"))
        action = r.get("action_type") or ""
        if action in ("MONTHLY_GENERATION", PREVIOUS_MONTH_ACTION):
            b["standard_credit"] += amt
        elif action == "SUPPLEMENTAL_CREDIT":
            b["supplemental_credit"] += amt
        elif action in ("CORRECTION", "IMPORT"):
            b["corrections"] += amt
        elif action in RESERVE_ACTIONS:
            b["reserved"] += -amt
        elif action in RETURN_ACTIONS:
            b["returns"] += amt
        elif action == "PAID_LEAVE_APPROVED":
            b["used"] += -amt
        elif action == "EXPIRY":
            b["expired"] += -amt
        else:
            b["other"] += amt
        b["closing_recorded"] = _round(r.get("new_balance"))
    # Closing is derived from the period's own flows, cumulatively, so an accepted
    # correction stamped to an earlier month propagates its delta into later periods
    # instead of being read as that month's whole running balance.
    # Reconcile the ledger with the balance actually held: whatever the ledger does
    # not explain is the verified opening snapshot (legacy balances carry no history).
    total_net = 0.0
    for b in buckets.values():
        total_net += (b["standard_credit"] + b["supplemental_credit"] + b["corrections"]
                      + b["returns"] + b["other"] - b["used"] - b["reserved"] - b["expired"])
    running = _round((current_balance or 0.0) - total_net) if current_balance is not None else 0.0
    baseline = running
    for key in sorted(buckets):
        b = buckets[key]
        net = (b["standard_credit"] + b["supplemental_credit"] + b["corrections"]
               + b["returns"] + b["other"] - b["used"] - b["reserved"] - b["expired"])
        running = round(running + net, 1)
        b["closing"] = running
        b["opening_snapshot"] = baseline
    return buckets


def _carry(buckets: dict, upto: tuple[int, int]) -> float:
    """Closing balance at the end of the period just before `upto`."""
    prior = [k for k in buckets if k < upto]
    if not prior:
        return 0.0
    last = max(prior)
    if upto[0] > last[0]:
        return 0.0  # positive entitlement never crosses the calendar year
    return _round(buckets[last]["closing"] or 0.0)


# --------------------------------------------------------------------------
# Effective availability (read-only; enforces the calendar-year boundary even when
# the expiry ledger row has not been posted yet — e.g. while writes are paused)
# --------------------------------------------------------------------------
async def effective_available(employee_id: str, emp: dict = None) -> float:
    """Spendable paid leave right now. A positive balance that belongs to an earlier
    calendar year is NOT spendable, whether or not its EXPIRY row has been written.
    Negative balances (an advance already committed against a new-year month) are
    returned unchanged. Performs no write of any kind."""
    emp = emp or await _db().employees.find_one(
        {"id": employee_id}, {"_id": 0, "available_paid_leave": 1, "paid_leave_expiry_year": 1})
    bal = _round((emp or {}).get("available_paid_leave"))
    if bal <= 0:
        return bal
    year = _today().year
    marker = (emp or {}).get("paid_leave_expiry_year")
    if marker is not None:
        return 0.0 if int(marker or 0) < year else bal
    last = await _db().paid_leave_history.find_one(
        {"employee_id": employee_id}, {"_id": 0, "changed_at": 1}, sort=[("changed_at", -1)])
    last_year = int(str((last or {}).get("changed_at") or "")[:4] or year)
    return 0.0 if last_year < year else bal


# --------------------------------------------------------------------------
# Mandatory same-year catch-up for a missed FIRST eligible month
# --------------------------------------------------------------------------
def _parse_date(v) -> Optional[date]:
    s = str(v or "")[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


async def catchup_review(y: int, m: int) -> tuple[list, list]:
    """(ready, needs_review) for employees whose verified first eligible month was the
    immediately preceding month of the SAME calendar year and who never received that
    month's standard award. January runs return nothing (Option A — a missed December
    entitlement is never turned into spendable January leave)."""
    if int(m) == 1:
        return [], []
    py, pm = int(y), int(m) - 1
    eligible, _ = await eligible_employees(y, m)
    prev = await get_period(py, pm)
    awarded = await _awarded_ids(py, pm)
    prev_awards = await _db().paid_leave_awards.count_documents(
        {"year": py, "month": pm, "kind": AWARD_KIND})
    prev_ledger = await _db().paid_leave_history.count_documents(
        {"year": py, "month": pm, "action_type": {"$in": list(CREDIT_ACTIONS) + ["IMPORT"]}})
    ready, review = [], []
    for e in eligible:
        cd = _parse_date(e.get("confirmation_date"))
        if not cd or (cd.year, cd.month) != (py, pm):
            continue  # the previous month was not this employee's first eligible month
        if e["id"] in awarded:
            continue  # already credited for that month — never credited twice
        base = {"employee_id": e["id"], "emp_code": D["emp_display_id"](e),
                "emp_name": e.get("full_name"), "team": e.get("team"),
                "department": e.get("department"),
                "confirmation_date": e.get("confirmation_date"),
                "entitlement_month": f"{py:04d}-{pm:02d}",
                "entitlement_label": _month_label(py, pm), "award_lookup": "none"}
        if prev.get("state") in (NOT_GENERATED, GENERATING):
            base["reason"] = (f"{_month_label(py, pm)} has no completed generation, so this is a "
                              "generation gap to review, not a missed first-month credit")
            review.append(base)
        elif prev.get("state") == LEGACY_CLOSED:
            base["reason"] = (f"{_month_label(py, pm)} is a closed historical period — a missing "
                              "credit there needs a reviewed adjustment")
            review.append(base)
        elif prev_ledger and not prev_awards:
            base["reason"] = (f"Legacy award backfill has not run for {_month_label(py, pm)}, so the "
                              "absence of an award row is not evidence of a missed credit")
            review.append(base)
        else:
            base["reason"] = (f"Confirmed on {e.get('confirmation_date')} after {_month_label(py, pm)} "
                              f"was generated and never credited for it — settles with this run")
            ready.append(base | {"employee": e})
    return ready, review


# --------------------------------------------------------------------------
# Standard credit (one award per employee-month, whatever the source)
# --------------------------------------------------------------------------
async def _credit(employees: list, y: int, m: int, source: str, current_user: dict,
                  operation_id: str, note: str) -> dict:
    """Issue the standard +1 once per employee-month. The unique index on
    (employee_id, year, month, kind) is the authority, so repeated clicks, a lost
    response, the automatic run, the supplemental action, the catch-up and a
    concurrent admin can never produce a second credit."""
    action = {"supplemental": "SUPPLEMENTAL_CREDIT",
              "catchup": PREVIOUS_MONTH_ACTION}.get(source, "MONTHLY_GENERATION")
    credited, already, failed = 0, 0, []
    for e in employees:
        # Revalidate against live data immediately before writing.
        ref = min(_today(), _month_last_day(y, m))
        fresh = await _db().employees.find_one({"id": e["id"], "is_deleted": {"$ne": True}}, {"_id": 0})
        ok, reason = D["is_confirmed_fulltime"](fresh or {}, ref)
        if not fresh or not ok or (fresh.get("employee_status") or "") != D["ACTIVE_STATUS"]:
            failed.append({"employee_id": e["id"], "emp_name": e.get("full_name"),
                           "reason": reason or "Employee is not Active"})
            continue
        try:
            await _db().paid_leave_awards.insert_one({
                "id": str(uuid.uuid4()), "employee_id": e["id"], "year": int(y), "month": int(m),
                "kind": AWARD_KIND, "source": source, "amount": STANDARD_CREDIT,
                "operation_id": operation_id, "emp_name": fresh.get("full_name"),
                "confirmation_date": fresh.get("confirmation_date"),
                "created_by": (current_user or {}).get("id"),
                "created_at": _now().isoformat(),
            })
        except Exception as exc:  # duplicate key → already credited
            if "duplicate" in str(exc).lower() or "E11000" in str(exc):
                already += 1
                continue
            failed.append({"employee_id": e["id"], "emp_name": fresh.get("full_name"),
                           "reason": "Credit could not be recorded"})
            continue
        prev = _round(fresh.get("available_paid_leave"))
        # Calendar-year expiry is settled before the new month's credit lands, so a
        # January run cannot carry an expired December balance forward.
        if await ensure_year_boundary(e["id"], fresh):
            refreshed = await _db().employees.find_one(
                {"id": e["id"]}, {"_id": 0, "available_paid_leave": 1})
            prev = _round((refreshed or {}).get("available_paid_leave"))
        await _db().employees.update_one({"id": e["id"]},
                                         {"$inc": {"available_paid_leave": STANDARD_CREDIT}})
        await D["write_history"](e["id"], fresh.get("full_name"), prev, prev + STANDARD_CREDIT,
                                 action, current_user, month=int(m), year=int(y), note=note)
        credited += 1
    return {"credited": credited, "already_credited": already, "failed": failed}


async def run_generation(y: int, m: int, source: str = "generate",
                         current_user: dict = None) -> dict:
    """The one validated monthly generation service — used by the manual action and by
    the automatic first-of-month run. Credits the standard +1 for the month, then
    settles any verified missed first eligible month of the previous same-year month.
    Never freezes the period."""
    _check_month(y, m)
    if writes_paused():
        raise HTTPException(status_code=503, detail=PAUSE_MESSAGE)
    p = await get_period(y, m)
    flags = _action_flags(p, y, m, 0)
    if not flags["can_generate"]:
        raise HTTPException(status_code=400,
                            detail=flags["reasons"].get("can_generate", "Generation is not available."))
    operation_id = str(uuid.uuid4())
    actor = current_user or {"id": f"system:{source}", "full_name": SOURCE_LABEL.get(source, source)}
    await _set_period(y, m, {"state": GENERATING,
                             "generation": {"status": "in_progress", "operation_id": operation_id,
                                            "source": source,
                                            "started_at": _now().isoformat(),
                                            "performed_by": actor.get("id"),
                                            "performed_by_name": actor.get("full_name") or actor.get("username")}})
    eligible, ineligible = await eligible_employees(y, m)
    recovered = await reconcile_awards(y, m, current_user)
    try:
        result = await _credit(eligible, y, m, source, current_user, operation_id,
                               f"Monthly +1 paid leave for {_month_label(y, m)}")
        # Mandatory same-year settlement of a missed FIRST eligible month.
        catch_ready, catch_review = await catchup_review(y, m)
        py, pm = (int(y), int(m) - 1) if int(m) > 1 else (int(y) - 1, 12)
        catch = {"credited": 0, "already_credited": 0, "failed": []}
        if catch_ready:
            catch = await _credit([r["employee"] for r in catch_ready], py, pm, "catchup",
                                  current_user, operation_id,
                                  f"Missed first eligible month {_month_label(py, pm)} settled with "
                                  f"the {_month_label(y, m)} generation")
    except Exception:
        await _set_period(y, m, {"state": GENERATING, "generation.status": "unresolved"})
        raise
    summary = {
        "status": "completed", "operation_id": operation_id, "source": source,
        "credited": result["credited"], "already_credited": result["already_credited"],
        "ineligible": len(ineligible), "failed": len(result["failed"]),
        "failed_rows": result["failed"][:50],
        "ineligible_rows": [{"employee_id": e["id"], "emp_name": e.get("full_name"), "reason": r}
                            for e, r in ineligible[:50]],
        "eligible": len(eligible),
        "recovered": recovered["repaired"],
        "catchup_credited": catch["credited"],
        "catchup_month": f"{py:04d}-{pm:02d}" if catch["credited"] else None,
        "catchup_under_review": len(catch_review),
        "catchup_rows": [{k: v for k, v in r.items() if k != "employee"} for r in catch_ready[:50]],
        "catchup_review_rows": catch_review[:50],
        "performed_by": actor.get("id"),
        "performed_by_name": actor.get("full_name") or actor.get("username"),
        "completed_at": _now().isoformat(),
    }
    # Successful generation opens the month for corrections — it never freezes it.
    await _set_period(y, m, {"state": OPEN, "generation": summary})
    if catch["credited"]:
        await _set_period(py, pm, {}, push={"catchup_runs": {
            "operation_id": operation_id, "credited": catch["credited"],
            "settled_with": f"{int(y):04d}-{int(m):02d}", "at": _now().isoformat(),
            "by_name": actor.get("full_name") or actor.get("username")}})
        await D["mark_advance_settled"](py, pm)
    await D["mark_advance_settled"](y, m)
    return {"message": (f"Credited {result['credited']} employee(s) for {_month_label(y, m)}. "
                        f"{result['already_credited']} already credited, {len(ineligible)} ineligible, "
                        f"{len(result['failed'])} failed."
                        + (f" Settled {catch['credited']} missed {_month_label(py, pm)} credit(s)."
                           if catch["credited"] else "")),
            "state": OPEN, **summary}


# --------------------------------------------------------------------------
# Read-only history (no write of any kind: no award, no expiry, no reconciliation)
# --------------------------------------------------------------------------
DESCRIPTIONS = {
    "MONTHLY_GENERATION": "Monthly Credit",
    "SUPPLEMENTAL_CREDIT": "Supplemental Credit (newly confirmed)",
    PREVIOUS_MONTH_ACTION: "Previous Eligible Month Credit",
    "IMPORT": "Excel Correction",
    "CORRECTION": "Excel Correction",
    "PAID_LEAVE_RESERVED": "Paid Leave Reserved (pending request)",
    "PAID_LEAVE_ADVANCE_RESERVED": "Advance Paid Leave Reserved",
    "PAID_LEAVE_APPROVED": "Paid Leave Approved (reservation finalised)",
    "PAID_LEAVE_REJECTED": "Paid Leave Returned (rejected)",
    "PAID_LEAVE_CANCELLED": "Paid Leave Returned (cancelled)",
    "PAID_LEAVE_RELEASED": "Paid Leave Returned",
    "MANUAL_ADJUSTMENT": "Adjustment",
    "EXPIRY": "Year-end Expiry",
}


def _row_kind(action: str) -> str:
    if action in ("MONTHLY_GENERATION", "SUPPLEMENTAL_CREDIT", PREVIOUS_MONTH_ACTION):
        return "credit"
    if action == "EXPIRY":
        return "expiry"
    if action in RESERVE_ACTIONS:
        return "reserved"
    if action == "PAID_LEAVE_APPROVED":
        return "used"
    if action in RETURN_ACTIONS:
        return "return"
    return "adjustment"


async def employee_history(employee_id: str, year: int, month: Optional[int] = None) -> dict:
    """Chronological paid-leave history for one employee. Read-only by construction —
    it reads `paid_leave_history`, `paid_leave_awards` and the stored balance and
    writes nothing, so opening or filtering it can never post an expiry or a credit."""
    emp = await _db().employees.find_one({"id": employee_id, "is_deleted": {"$ne": True}}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    stored = _round(emp.get("available_paid_leave"))
    buckets = await _employee_flows(employee_id, stored)
    rows = await _db().paid_leave_history.find(
        {"employee_id": employee_id}, {"_id": 0}).sort("changed_at", 1).to_list(5000)
    out, years = [], set()
    for r in rows:
        py, pm = _period_of(r)
        years.add(py)
        if int(py) != int(year) or (month and int(pm) != int(month)):
            continue
        action = r.get("action_type") or ""
        amt = _round(r.get("change_amount"))
        kind = _row_kind(action)
        out.append({
            "id": r.get("id"), "date": str(r.get("changed_at") or "")[:10],
            "changed_at": r.get("changed_at"),
            "entitlement_month": f"{py:04d}-{pm:02d}" if py else None,
            "entitlement_label": _month_label(py, pm) if py else "—",
            "action_type": action, "kind": kind,
            "description": DESCRIPTIONS.get(action, action.replace("_", " ").title()),
            "note": r.get("note"),
            "opening": _round(r.get("previous_balance")),
            "credit": amt if kind == "credit" else 0.0,
            "used": -amt if kind == "used" else 0.0,
            "reserved": -amt if kind == "reserved" else 0.0,
            "returned": amt if kind == "return" else 0.0,
            "expired": -amt if kind == "expiry" else 0.0,
            "adjustment": amt if kind == "adjustment" else 0.0,
            "available_after": _round(r.get("new_balance")),
            "by": r.get("changed_by_name"),
        })
    out.sort(key=lambda r: (str(r["changed_at"]), str(r["id"])))
    scope = [k for k in buckets if k[0] == int(year) and (not month or k[1] == int(month))]
    agg = _blank_bucket()
    for k in scope:
        for f in agg:
            if f not in ("closing", "closing_recorded", "opening_snapshot"):
                agg[f] += buckets[k][f]
    first = (int(year), int(month)) if month else (int(year), 1)
    summary = {
        "opening": _carry(buckets, first),
        "credited": _round(agg["standard_credit"] + agg["supplemental_credit"]),
        "corrections": _round(agg["corrections"]),
        "used": _round(agg["used"]),
        "reserved": _round(agg["reserved"]),
        "returned": _round(agg["returns"]),
        "expired": _round(agg["expired"]),
        "available_now": stored,
        "spendable_now": await effective_available(employee_id, emp),
    }
    return {"employee": {"employee_id": emp["id"], "emp_code": D["emp_display_id"](emp),
                         "emp_name": emp.get("full_name"), "department": emp.get("department"),
                         "team": emp.get("team"), "employee_status": emp.get("employee_status"),
                         "employment_type": emp.get("employment_type"),
                         "confirmation_date": emp.get("confirmation_date")},
            "year": int(year), "month": int(month) if month else None,
            "available_years": sorted(y2 for y2 in years if y2) or [_today().year],
            "summary": summary, "rows": out, "read_only": True}


async def generation_history(year: int) -> list:
    """Per-month generation record for a year: genuine recorded information only.
    Missing information is reported as unavailable rather than invented."""
    out = []
    periods = {(p["year"], p["month"]): p for p in await _db().paid_leave_periods.find(
        {"year": int(year)}, {"_id": 0}).to_list(50)}
    legacy = {(r["year"], r["month"]): r for r in await _db().paid_leave_generation.find(
        {"year": int(year)}, {"_id": 0}).to_list(50)}
    for m in range(1, 13):
        p = periods.get((int(year), m))
        lg = legacy.get((int(year), m))
        if not p and not lg:
            state = (await get_period(int(year), m)).get("state", NOT_GENERATED)
            out.append({"year": int(year), "month": m, "label": _month_label(year, m),
                        "state": state, "state_label": STATE_LABEL.get(state),
                        "generation": None, "available": False})
            continue
        gen = (p or {}).get("generation") or ({
            "status": "completed", "source": lg.get("method") or "legacy",
            "credited": lg.get("count"), "performed_by_name": lg.get("performed_by_name"),
            "completed_at": lg.get("created_at"), "legacy": True} if lg else None)
        state = (p or await get_period(int(year), m)).get("state", NOT_GENERATED)
        awards = await _db().paid_leave_awards.find(
            {"year": int(year), "month": m, "kind": AWARD_KIND}, {"_id": 0, "source": 1}).to_list(20000)
        by_source: dict = {}
        for a in awards:
            by_source[a.get("source") or "unknown"] = by_source.get(a.get("source") or "unknown", 0) + 1
        out.append({
            "year": int(year), "month": m, "label": _month_label(year, m),
            "state": state, "state_label": STATE_LABEL.get(state),
            "generation": gen,
            "source": (gen or {}).get("source"),
            "source_label": SOURCE_LABEL.get((gen or {}).get("source"), (gen or {}).get("source")),
            "completed_at": (gen or {}).get("completed_at"),
            "eligible": (gen or {}).get("eligible"),
            "credited": (gen or {}).get("credited"),
            "already_credited": (gen or {}).get("already_credited"),
            "failed": (gen or {}).get("failed"),
            "catchup_credited": (gen or {}).get("catchup_credited"),
            "catchup_under_review": (gen or {}).get("catchup_under_review"),
            "supplemental_runs": (p or {}).get("supplemental_runs") or [],
            "catchup_runs": (p or {}).get("catchup_runs") or [],
            "corrections": (p or {}).get("corrections") or [],
            "freeze": (p or {}).get("freeze"),
            "awards_by_source": by_source,
            "available": True,
            "legacy": bool((p or {}).get("legacy") or lg),
        })
    return out


# --------------------------------------------------------------------------
# Router
# --------------------------------------------------------------------------
def get_router(deps: dict) -> APIRouter:
    D.update(deps)
    get_current_user = deps["get_current_user"]
    require_admin = deps["require_admin"]
    require_any_admin = deps["require_any_admin"]
    router = APIRouter(prefix="/api/admin/paid-leave")

    @router.get("/period")
    async def period_status(year: int, month: Optional[int] = None,
                            current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        if month is None:
            return {"year": int(year), "month": None, "scope": "annual",
                    "state": "annual", "state_label": "Annual report (view only)",
                    "can_generate": False, "can_import": False, "can_freeze": False,
                    "can_credit_new": False, "can_export": True,
                    "reasons": {"can_generate": "Select a single month to run monthly actions.",
                                "can_import": "Select a single month to upload corrections.",
                                "can_freeze": "Select a single month to freeze.",
                                "can_credit_new": "Select a single month to credit newly confirmed employees."}}
        _check_month(year, month)
        p = await get_period(year, month)
        ready, review = await credit_review(year, month)
        missing = ready
        eligible, _ = await eligible_employees(year, month)
        flags = _action_flags(p, year, month, len(missing))
        return {
            "year": int(year), "month": int(month), "scope": "month",
            "state": p.get("state", NOT_GENERATED),
            "state_label": STATE_LABEL.get(p.get("state", NOT_GENERATED)),
            "legacy": bool(p.get("legacy")),
            "generation": p.get("generation"),
            "freeze": p.get("freeze"),
            "corrections": p.get("corrections") or [],
            "revision": await _period_revision(year, month),
            "eligible_count": len(eligible),
            "missing_credit_count": len(missing),
            "under_review_count": len(review),
            "frozen_message": FROZEN_MESSAGE if p.get("state") == FROZEN else (
                LEGACY_CLOSED_MESSAGE if p.get("state") == LEGACY_CLOSED else None),
            "writes_paused": writes_paused(),
            "pause_message": PAUSE_MESSAGE if writes_paused() else None,
            **flags,
        }

    @router.get("/newly-confirmed")
    async def newly_confirmed(year: int, month: int,
                              current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        _check_month(year, month)
        ready, review = await credit_review(year, month)
        strip = lambda rows: [{k: v for k, v in r.items() if k != "employee"} for r in rows]  # noqa: E731
        catch_ready, catch_review = await catchup_review(year, month)
        return {"year": int(year), "month": int(month), "count": len(ready),
                "amount": STANDARD_CREDIT,
                "employees": strip(ready[:500]),
                "review_count": len(review), "needs_review": strip(review[:500]),
                "catchup_pending": strip(catch_ready[:500]),
                "catchup_under_review": catch_review[:500],
                "note": "This review issues no credit. Rows under review are excluded until an "
                        "authorised adjustment resolves the evidence."}

    @router.get("/generation-history")
    async def generation_history_route(year: int, current_user: dict = Depends(get_current_user)):
        """Read-only. Never generates, freezes, reconciles or posts an expiry."""
        require_any_admin(current_user)
        return {"year": int(year), "months": await generation_history(int(year)), "read_only": True}

    @router.get("/employee-history")
    async def employee_history_route(employee_id: str, year: int, month: Optional[int] = None,
                                     current_user: dict = Depends(get_current_user)):
        """Read-only paid-leave history of one employee for the admin pop-up."""
        require_any_admin(current_user)
        if month is not None:
            _check_month(year, month)
        return await employee_history(employee_id, int(year), int(month) if month else None)

    @router.post("/generate")
    async def generate(body: dict = Body(...), current_user: dict = Depends(get_current_user)):
        require_admin(current_user)
        _assert_not_paused()
        return await run_generation(int(body.get("year")), int(body.get("month")),
                                    "generate", current_user)

    @router.post("/credit-newly-confirmed")
    async def credit_newly_confirmed(body: dict = Body(...),
                                     current_user: dict = Depends(get_current_user)):
        require_admin(current_user)
        _assert_not_paused()
        y, m = int(body.get("year")), int(body.get("month"))
        _check_month(y, m)
        p = await get_period(y, m)
        if p.get("state") not in (OPEN, FROZEN):
            raise HTTPException(status_code=400,
                                detail=LEGACY_CLOSED_MESSAGE if p.get("state") == LEGACY_CLOSED
                                else "Run the monthly generation before crediting newly confirmed employees.")
        # Finish any credit interrupted mid-write before deciding who is missing.
        recovered = await reconcile_awards(y, m, current_user)
        ready, review = await credit_review(y, m)
        rows = [r["employee"] for r in ready]
        operation_id = str(uuid.uuid4())
        result = await _credit(rows, y, m, "supplemental", current_user, operation_id,
                               f"Newly confirmed — standard credit for {_month_label(y, m)}")
        await _set_period(y, m, {}, push={"supplemental_runs": {
            "operation_id": operation_id, "credited": result["credited"],
            "already_credited": result["already_credited"], "failed": len(result["failed"]),
            "at": _now().isoformat(), "by": current_user["id"],
            "by_name": current_user.get("full_name") or current_user.get("username"),
            "reason": (body.get("reason") or "Newly confirmed employees")}})
        await D["mark_advance_settled"](y, m)
        # The month's state (including a freeze) is deliberately left unchanged.
        return {"message": f"Credited {result['credited']} newly confirmed employee(s) for {_month_label(y, m)}.",
                "state": p.get("state"), "recovered": recovered["repaired"],
                "under_review": len(review), **result}

    @router.post("/freeze")
    async def freeze(body: dict = Body(...), current_user: dict = Depends(get_current_user)):
        require_admin(current_user)
        _assert_not_paused()
        y, m = int(body.get("year")), int(body.get("month"))
        _check_month(y, m)
        p = await get_period(y, m)
        if p.get("state") == FROZEN:
            return {"message": f"{_month_label(y, m)} is already frozen.", "state": FROZEN,
                    "freeze": p.get("freeze"), "no_change": True}
        flags = _action_flags(p, y, m, 0)
        if not flags["can_freeze"]:
            raise HTTPException(status_code=400,
                                detail=flags["reasons"].get("can_freeze", "Freeze is not available."))
        await _set_period(y, m, {"state": FROZEN, "freeze": {
            "by": current_user["id"],
            "by_name": current_user.get("full_name") or current_user.get("username"),
            "at": _now().isoformat(),
            "revision": await _period_revision(y, m),
            "reason": body.get("reason") or "",
        }})
        return {"message": f"{_month_label(y, m)} is now frozen. {FROZEN_MESSAGE}", "state": FROZEN}

    # ---------------- report ----------------
    async def _report_rows(y: int, month: Optional[int], search: Optional[str]) -> list:
        # Everyone eligible in the period plus anyone who has ledger history there,
        # so inactive employees keep their history.
        eligible, _ = await eligible_employees(y, month or 12)
        ids = {e["id"]: e for e in eligible}
        hist_q = {"year": int(y)} if month is None else {"year": int(y), "month": int(month)}
        for r in await _db().paid_leave_history.find(hist_q, {"_id": 0, "employee_id": 1}).to_list(20000):
            ids.setdefault(r["employee_id"], None)
        out = []
        for emp_id, emp in ids.items():
            if emp is None:
                emp = await _db().employees.find_one({"id": emp_id}, {"_id": 0}) or {"id": emp_id}
            buckets = await _employee_flows(emp_id, _round(emp.get("available_paid_leave")))
            if month is None:
                months = [k for k in buckets if k[0] == int(y)]
                flows = _blank_bucket()
                for k in months:
                    for f in flows:
                        if f not in ("closing", "closing_recorded", "opening_snapshot"):
                            flows[f] += buckets[k][f]
                closing_before_expiry = 0.0
                if months:
                    last = max(months)
                    closing_before_expiry = _round((buckets[last]["closing"] or 0.0)
                                                   + buckets[last]["expired"])
                row = {**flows, "closing_before_expiry": closing_before_expiry,
                       "expired": _round(flows["expired"]),
                       "carry_to_next_year": 0.0,
                       "closing": _round(buckets[max(months)]["closing"]) if months else 0.0}
            else:
                key = (int(y), int(month))
                b = buckets.get(key, _blank_bucket())
                opening = _carry(buckets, key)
                closing = b["closing"]
                if closing is None:
                    closing = opening
                # Historical closing keeps the unused balance that stood before the
                # year-end expiry was posted; the expiry is reported separately.
                row = {**{k: _round(v) for k, v in b.items()
                          if k not in ("closing", "closing_recorded", "opening_snapshot")},
                       "opening": _round(opening),
                       "closing": _round(closing + b["expired"]),
                       "closing_after_expiry": _round(closing)}
            row.update({
                "employee_id": emp_id, "emp_code": D["emp_display_id"](emp),
                "emp_name": emp.get("full_name") or "", "team": emp.get("team") or "",
                "department": emp.get("department") or "",
                "employee_status": emp.get("employee_status") or "",
                "available_paid_leave": _round(emp.get("available_paid_leave")),
                "has_history": any(k[0] == int(y) for k in buckets),
            })
            out.append(row)
        q = (search or "").strip().lower()
        if q:
            out = [r for r in out if q in r["emp_name"].lower() or q in r["team"].lower()
                   or q in r["emp_code"].lower()]
        out.sort(key=lambda r: r["emp_name"].lower())
        return out

    @router.get("/report")
    async def report(year: int, month: Optional[int] = None, search: Optional[str] = None,
                     current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        rows = await _report_rows(year, month, search)
        totals = {k: _round(sum(r.get(k) or 0 for r in rows)) for k in
                  ("standard_credit", "supplemental_credit", "corrections", "used", "reserved",
                   "returns", "expired")}
        if month is None:
            totals["closing_before_expiry"] = _round(sum(r.get("closing_before_expiry") or 0 for r in rows))
            totals["carry_to_next_year"] = 0.0
        p = await get_period(year, month) if month else {"state": "annual"}
        return {"year": int(year), "month": month, "state": p.get("state"),
                "provisional": p.get("state") in (NOT_GENERATED, GENERATING, OPEN),
                "count": len(rows), "rows": rows, "totals": totals}

    # ---------------- export ----------------
    @router.get("/export")
    async def export(year: int, month: Optional[int] = None, search: Optional[str] = None,
                     current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        from openpyxl.styles import Font, PatternFill, Protection
        rows = await _report_rows(year, month, search)
        p = await get_period(year, month) if month else {"state": "annual"}
        editable = month is not None and p.get("state") == OPEN
        revision = await _period_revision(year, month) if month else 0
        ref = str(uuid.uuid4())

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Paid Leave"
        if month is None:
            headers = ["Employee ID", "Employee Name", "Department", "Team", "Year",
                       "Total Standard Credits", "Total Supplemental Credits", "Total Corrections",
                       "Approved Usage", "Pending Reservations", "Returns",
                       "Closing Before Expiry", "Expired", "Carry To Next Year"]
        else:
            headers = EXPORT_HEADERS
        ws.append(headers)
        for c in ws[1]:
            c.font = Font(bold=True)
        fill = PatternFill("solid", fgColor="FFF2CC")
        for r in rows:
            if month is None:
                ws.append([r["emp_code"], r["emp_name"], r["department"], r["team"], int(year),
                           r["standard_credit"], r["supplemental_credit"], r["corrections"],
                           r["used"], r["reserved"], r["returns"],
                           r["closing_before_expiry"], r["expired"], 0])
            else:
                ws.append([r["emp_code"], r["emp_name"], r["department"], r["team"], int(year),
                           calendar.month_name[int(month)], r["opening"], r["standard_credit"],
                           r["supplemental_credit"], r["corrections"], r["used"], r["reserved"],
                           r["closing"]])
        widths = {"A": 16, "B": 30, "C": 22, "D": 22, "E": 10, "F": 14}
        for col, width in widths.items():
            ws.column_dimensions[col].width = width
        for col in [chr(ord("G") + i) for i in range(len(headers) - 6)]:
            ws.column_dimensions[col].width = 18
        ws.freeze_panes = "A2"
        # Protection keeps identity/period cells locked while column widths stay
        # resizable; the server re-validates everything on import regardless.
        ws.protection.sheet = True
        ws.protection.password = "paidleave"
        ws.protection.formatColumns = False
        ws.protection.formatRows = False
        for row in ws.iter_rows(min_row=2, max_row=max(1, ws.max_row)):
            for cell in row:
                is_editable = editable and cell.column == EDITABLE_COL
                cell.protection = Protection(locked=not is_editable)
                if is_editable:
                    cell.fill = fill

        meta = wb.create_sheet("Manifest")
        kind = ("Correction workbook (editable)" if editable else
                ("Annual report (read only)" if month is None else "Monthly report (read only)"))
        for k, v in (("Export Reference", ref), ("Template", "paid-leave-v2"), ("Type", kind),
                     ("Year", int(year)), ("Month", int(month) if month else "All months"),
                     ("Period State", p.get("state")), ("Financial Revision", revision),
                     ("Employees Included", len(rows)),
                     ("Exported At", _now().isoformat()),
                     ("Editable Column", EXPORT_HEADERS[-1] if editable else "None")):
            meta.append([k, v])
        meta.column_dimensions["A"].width = 24
        meta.column_dimensions["B"].width = 44
        meta.protection.sheet = True

        await _db().paid_leave_exports.insert_one({
            "id": ref, "year": int(year), "month": int(month) if month else None,
            "revision": revision, "state": p.get("state"), "editable": editable,
            "rows": {r["emp_code"]: r.get("closing" if month else "closing_before_expiry")
                     for r in rows},
            "employee_ids": {r["emp_code"]: r["employee_id"] for r in rows},
            "created_at": _now().isoformat(), "created_by": current_user["id"],
        })
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        label = f"{year}" if month is None else f"{year}_{int(month):02d}"
        suffix = "annual_report" if month is None else ("correction" if editable else "report")
        return StreamingResponse(
            buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=paid_leave_{label}_{suffix}.xlsx",
                     "X-Export-Reference": ref})

    # ---------------- import ----------------
    async def _read_correction_file(content: bytes, y: int, m: int) -> dict:
        try:
            wb = openpyxl.load_workbook(io.BytesIO(content), data_only=False)
        except Exception:
            raise HTTPException(status_code=400, detail="Unable to read the uploaded Excel file.")
        if "Manifest" not in wb.sheetnames:
            raise HTTPException(status_code=400,
                                detail="This is not a Paid Leave correction workbook. Download a fresh export first.")
        meta = {str(r[0]): r[1] for r in wb["Manifest"].iter_rows(values_only=True) if r and r[0]}
        if str(meta.get("Template")) != "paid-leave-v2":
            raise HTTPException(status_code=400, detail="Unsupported workbook template.")
        if "editable" not in str(meta.get("Type", "")).lower():
            raise HTTPException(status_code=400,
                                detail="Report workbooks cannot be used as correction templates. Download the open month's correction workbook.")
        if int(meta.get("Year") or 0) != int(y) or int(meta.get("Month") or 0) != int(m):
            raise HTTPException(status_code=400,
                                detail=f"This workbook belongs to {meta.get('Month')}/{meta.get('Year')}, not {_month_label(y, m)}.")
        ws = wb["Paid Leave"]
        all_rows = list(ws.iter_rows(values_only=True))
        headers = [str(h or "").strip() for h in (all_rows[0] if all_rows else [])]
        if headers != EXPORT_HEADERS:
            raise HTTPException(status_code=400, detail="The workbook columns were changed. Download a fresh export.")
        return {"ref": str(meta.get("Export Reference") or ""),
                "revision": int(meta.get("Financial Revision") or 0),
                "rows": all_rows[1:]}

    async def _validate_correction(content: bytes, y: int, m: int) -> dict:
        parsed = await _read_correction_file(content, y, m)
        export_doc = await _db().paid_leave_exports.find_one({"id": parsed["ref"]}, {"_id": 0})
        if not export_doc:
            raise HTTPException(status_code=400,
                                detail="This workbook was not issued by the system (unknown export reference). Download a fresh export.")
        current_revision = await _period_revision(y, m)
        stale = int(export_doc.get("revision") or 0) != int(current_revision)
        errors, changes, unchanged, seen = [], [], 0, set()
        for i, raw in enumerate(parsed["rows"], start=2):
            row = list(raw) + [None] * (len(EXPORT_HEADERS) - len(raw))
            code = ("" if row[0] is None else str(row[0]).strip())
            value = row[EDITABLE_COL - 1]
            if not code and value is None:
                continue
            if not code:
                errors.append({"row": i, "employee_id": "", "reason": "Missing Employee ID"})
                continue
            if code in seen:
                errors.append({"row": i, "employee_id": code, "reason": "Duplicate Employee ID in file"})
                continue
            seen.add(code)
            emp_id = (export_doc.get("employee_ids") or {}).get(code)
            emp = await _db().employees.find_one(
                {"is_deleted": {"$ne": True}, "$or": [{"id": emp_id or "__none__"},
                                                      {"custom_employee_id": code},
                                                      {"emp_id": code}, {"id": code}]}, {"_id": 0})
            if not emp:
                errors.append({"row": i, "employee_id": code, "reason": "Employee ID not found"})
                continue
            # Protected identity / period fields must match the authoritative record.
            if str(row[1] or "").strip().lower() != str(emp.get("full_name") or "").strip().lower():
                errors.append({"row": i, "employee_id": code,
                               "reason": f"Employee Name was changed (system: '{emp.get('full_name')}')"})
                continue
            if int(row[4] or 0) != int(y) or str(row[5] or "").strip() != calendar.month_name[int(m)]:
                errors.append({"row": i, "employee_id": code, "reason": "Year/Month cell was changed"})
                continue
            if isinstance(value, str) and value.strip().startswith("="):
                errors.append({"row": i, "employee_id": code,
                               "reason": "Formulas are not allowed in Available Paid Leave"})
                continue
            if value is None or str(value).strip() == "":
                errors.append({"row": i, "employee_id": code,
                               "reason": "Available Paid Leave is blank — enter the intended balance"})
                continue
            try:
                target = round(float(str(value).strip()), 2)
            except (TypeError, ValueError):
                errors.append({"row": i, "employee_id": code, "reason": f"Invalid value: '{value}'"})
                continue
            if abs(target * 2 - round(target * 2)) > 1e-9:
                errors.append({"row": i, "employee_id": code, "reason": "Use full or half days (0.5 steps)"})
                continue
            current = _round(emp.get("available_paid_leave"))
            if target < -1e-9:
                outstanding = _round(await _outstanding_commitment(emp["id"]))
                if target < -outstanding - 1e-9:
                    errors.append({"row": i, "employee_id": code,
                                   "reason": "A negative balance must be backed by an existing advance or reservation"})
                    continue
            delta = round(target - current, 1)
            if abs(delta) < 1e-9:
                unchanged += 1
                continue
            changes.append({"row": i, "employee_id": emp["id"], "emp_code": code,
                            "emp_name": emp.get("full_name"), "old_value": current,
                            "new_value": _round(target), "delta": delta})
        return {"export_ref": parsed["ref"], "file_revision": int(export_doc.get("revision") or 0),
                "current_revision": current_revision, "stale": stale, "errors": errors,
                "changes": changes, "unchanged": unchanged,
                "total_rows": len(parsed["rows"])}

    async def _outstanding_commitment(employee_id: str) -> float:
        rows = await _db().leaves.find(
            {"employee_id": employee_id, "consider_as_paid_leave": True,
             "paid_leave_reservation_status": "reserved"},
            {"_id": 0, "paid_leave_amount": 1}).to_list(200)
        return sum(float(r.get("paid_leave_amount") or 0) for r in rows)

    def _file_hash(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    @router.post("/import/preview")
    async def import_preview(year: int, month: int, file: UploadFile = FastAPIFile(...),
                             current_user: dict = Depends(get_current_user)):
        require_admin(current_user)
        _check_month(year, month)
        p = await get_period(year, month)
        if p.get("state") != OPEN:
            raise HTTPException(status_code=400, detail=_action_flags(p, year, month, 0)["reasons"]
                                .get("can_import", "Corrections are not available for this month."))
        content = await file.read()
        result = await _validate_correction(content, year, month)
        receipt = await _db().paid_leave_receipts.find_one(
            {"year": int(year), "month": int(month), "file_hash": _file_hash(content)}, {"_id": 0})
        return {"year": int(year), "month": int(month), "file_name": file.filename,
                "file_hash": _file_hash(content), "already_applied": bool(receipt),
                "receipt": receipt, "valid": not result["errors"] and not result["stale"],
                **result}

    @router.post("/import/confirm")
    async def import_confirm(year: int, month: int, reason: str = "",
                             file: UploadFile = FastAPIFile(...),
                             current_user: dict = Depends(get_current_user)):
        require_admin(current_user)
        _assert_not_paused()
        _check_month(year, month)
        if not (reason or "").strip():
            raise HTTPException(status_code=400, detail="A correction reason is required.")
        content = await file.read()
        fhash = _file_hash(content)
        prior = await _db().paid_leave_receipts.find_one(
            {"year": int(year), "month": int(month), "file_hash": fhash}, {"_id": 0})
        if prior:
            # Identical replay → return the original receipt, change nothing.
            return {"success": True, "replay": True, "applied": 0, "receipt": prior,
                    "message": "This exact file was already applied — no changes were made."}
        result = await _validate_correction(content, year, month)
        if result["errors"]:
            return {"success": False, "applied": 0, "message":
                    "The workbook contains validation errors. No changes were applied.", **result}
        if result["stale"]:
            return {"success": False, "applied": 0, "message":
                    "This export is out of date — paid leave changed after it was downloaded. "
                    "Download a fresh export and re-apply your corrections.", **result}
        # Re-check authority, period state and revision at commit time.
        p = await get_period(year, month)
        if p.get("state") != OPEN:
            raise HTTPException(status_code=409, detail=FROZEN_MESSAGE if p.get("state") == FROZEN
                                else "The month is no longer open for corrections.")
        if await _period_revision(year, month) != result["current_revision"]:
            return {"success": False, "applied": 0, "message":
                    "Paid leave changed while the preview was open. Download a fresh export.", **result}
        operation_id = str(uuid.uuid4())
        applied = []
        for ch in result["changes"]:
            await _db().employees.update_one({"id": ch["employee_id"]},
                                             {"$inc": {"available_paid_leave": ch["delta"]}})
            await D["write_history"](ch["employee_id"], ch["emp_name"], ch["old_value"],
                                     ch["new_value"], "CORRECTION", current_user,
                                     month=int(month), year=int(year),
                                     note=f"Correction ({reason.strip()}) — operation {operation_id}")
            applied.append(ch)
        receipt = {
            "id": str(uuid.uuid4()), "year": int(year), "month": int(month), "file_hash": fhash,
            "export_ref": result["export_ref"], "operation_id": operation_id,
            "reason": reason.strip(), "applied_rows": len(applied),
            "changes": applied[:500], "created_at": _now().isoformat(),
            "created_by": current_user["id"],
            "created_by_name": current_user.get("full_name") or current_user.get("username"),
        }
        await _db().paid_leave_receipts.insert_one(dict(receipt))
        receipt.pop("_id", None)
        await _set_period(year, month, {}, push={"corrections": {
            "at": receipt["created_at"], "by": current_user["id"],
            "by_name": receipt["created_by_name"], "reason": receipt["reason"],
            "rows": len(applied), "export_ref": result["export_ref"],
            "operation_id": operation_id}})
        return {"success": True, "replay": False, "applied": len(applied), "receipt": receipt,
                "message": f"Applied {len(applied)} correction(s) for {_month_label(year, month)}.",
                **result}

    return router


async def ensure_indexes(db):
    """Credit uniqueness is enforced by the database, not by application logic."""
    try:
        await db.paid_leave_awards.create_index(
            [("employee_id", 1), ("year", 1), ("month", 1), ("kind", 1)],
            unique=True, name="uniq_employee_period_award")
    except Exception:
        pass
    for coll, spec, name in (
        (db.paid_leave_periods, [("year", 1), ("month", 1)], "uniq_paid_leave_period"),
        (db.paid_leave_receipts, [("year", 1), ("month", 1), ("file_hash", 1)], "uniq_paid_leave_receipt"),
    ):
        try:
            await coll.create_index(spec, unique=True, name=name)
        except Exception:
            pass
    try:
        await db.paid_leave_history.create_index([("employee_id", 1), ("changed_at", 1)],
                                                 name="paid_leave_history_emp_time")
    except Exception:
        pass


# --------------------------------------------------------------------------
# Automatic monthly generation (reuses the existing APScheduler/IST pattern).
# OFF unless PAID_LEAVE_AUTO_GENERATION=1 is set in the backend environment, so
# no production automation starts without an explicit, authorised switch.
# --------------------------------------------------------------------------
AUTO_ENV = "PAID_LEAVE_AUTO_GENERATION"


def auto_generation_enabled() -> bool:
    return str(os.environ.get(AUTO_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


async def run_scheduled_generation() -> dict:
    """One automatic monthly run for the current IST month. Idempotent: the award
    index rejects a second standard credit, so a duplicate tick, a restart or a
    manual Generate for the same month changes nothing."""
    today = _today()
    y, m = today.year, today.month
    p = await get_period(y, m)
    if p.get("state") != NOT_GENERATED and not _stalled_run(p):
        return {"skipped": True, "reason": f"{_month_label(y, m)} is already {p.get('state')}",
                "year": y, "month": m}
    if writes_paused():
        return {"skipped": True, "reason": "paid-leave writes are paused", "year": y, "month": m}
    return await run_generation(y, m, "automatic", None)


def start_auto_generation_scheduler(db):
    """Attach the 1st-of-month 00:05 IST job. Returns None when the switch is off."""
    import logging
    logger = logging.getLogger("hrms.paidleave.scheduler")
    if not auto_generation_enabled():
        logger.info(f"[paid-leave:auto] disabled ({AUTO_ENV} is not set) — generation stays manual")
        return None
    import pytz
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    tz = pytz.timezone("Asia/Kolkata")
    scheduler = AsyncIOScheduler(timezone=tz)

    async def _job():
        try:
            out = await run_scheduled_generation()
            logger.info(f"[paid-leave:auto] {out.get('message') or out.get('reason')}")
        except Exception:
            logger.exception("[paid-leave:auto] monthly generation tick failed")

    scheduler.add_job(_job, CronTrigger(day=1, hour=0, minute=5, timezone=tz),
                      id="monthly_paid_leave_generation", max_instances=1,
                      coalesce=True, replace_existing=True)
    scheduler.start()
    logger.info("[paid-leave:auto] scheduler started — 1st of month 00:05 IST")
    return scheduler
