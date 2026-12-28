"""Paid Leave — rollback write-pause switch (PAID_LEAVE_WRITES_PAUSED).

Proves that the pause stops exactly the entitlement write paths (generation,
supplemental credit, award recovery, correction import, freeze, lazy expiry),
that ordinary leave processing keeps working, and that nothing is deleted.
Isolated database + controlled IST clock.
"""
import asyncio
import os
import sys
import uuid
from datetime import datetime

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
os.environ['DB_NAME'] = 'hrms_paidleave_test'
sys.path.insert(0, '/app/backend')

from fastapi import HTTPException  # noqa: E402

import server  # noqa: E402
import paid_leave_v2 as plv  # noqa: E402

assert os.environ['DB_NAME'].endswith('_test'), 'refusing to run outside the isolated DB'

PASSED, FAILED = 0, []
CLOCK = {"now": datetime(2026, 12, 10, 10, 0, tzinfo=server.IST)}
HR = {"id": "hr-test", "role": "hr", "username": "hr.test", "full_name": "HR Tester"}
db = None
EP = {}


def at(y, m, d=10, h=10):
    CLOCK["now"] = datetime(y, m, d, h, 0, tzinfo=server.IST)


def pause(on: bool):
    if on:
        os.environ[plv.PAUSE_ENV] = "1"
    else:
        os.environ.pop(plv.PAUSE_ENV, None)


def check(name, got, expected):
    global PASSED
    if got == expected:
        PASSED += 1
        print(f"PASS  {name}: {got}")
    else:
        FAILED.append(name)
        print(f"FAIL  {name}: got {got!r} expected {expected!r}")


async def err(coro):
    try:
        await coro
        return (None, "no error raised")
    except HTTPException as exc:
        return (exc.status_code, str(exc.detail))


def ep(method, path):
    return EP[(method, f"/api/admin/paid-leave{path}")]


async def mkemp(name, confirmation_date="2026-01-10", balance=0.0, expiry_year=None):
    emp = {"id": f"pl-{uuid.uuid4().hex[:8]}", "custom_employee_id": f"T{uuid.uuid4().hex[:4].upper()}",
           "full_name": name, "employment_type": "Full-time", "employee_status": "Active",
           "confirmation_date": confirmation_date, "date_of_joining": "2025-01-01",
           "team": "Research A", "department": "Research Unit", "available_paid_leave": balance,
           "paid_leave_expiry_year": expiry_year, "is_deleted": False}
    await db.employees.insert_one(dict(emp))
    return emp


async def bal(emp):
    row = await db.employees.find_one({"id": emp["id"]}, {"_id": 0, "available_paid_leave": 1})
    return round(float(row.get("available_paid_leave") or 0.0), 1)


async def apply_leave(emp, start, split="Full Day", paid=True, ltype="Casual"):
    data = server.EmployeeLeaveCreate(leave_type=ltype, leave_split=split, start_date=start,
                                      end_date=start, reason="isolated test",
                                      consider_as_paid_leave=paid)
    return await server.apply_employee_leave(data, {"id": f"u-{emp['id']}", "role": "employee",
                                                    "employee_id": emp["id"],
                                                    "full_name": emp["full_name"]})


async def counts():
    return {c: await db[c].count_documents({}) for c in
            ("paid_leave_history", "paid_leave_awards", "paid_leave_periods",
             "paid_leave_expiry", "paid_leave_receipts", "paid_leave_exports", "leaves")}


async def reset_db():
    for coll in ("employees", "leaves", "paid_leave_history", "paid_leave_awards",
                 "paid_leave_periods", "paid_leave_exports", "paid_leave_receipts",
                 "paid_leave_generation", "paid_leave_expiry", "notifications"):
        await db[coll].delete_many({})


async def main():
    global EP, db
    from motor.motor_asyncio import AsyncIOMotorClient
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    server.db = db

    async def _noop(*a, **k):
        return None
    server.notify_role = _noop
    server.log_audit = _noop
    server.get_ist_now = lambda: CLOCK["now"]

    router = plv.get_router({
        "db": db, "get_current_user": lambda: HR,
        "require_admin": server.require_admin, "require_any_admin": server.require_any_admin,
        "get_ist_now": lambda: CLOCK["now"],
        "is_confirmed_fulltime": server._is_confirmed_fulltime,
        "emp_display_id": server._emp_display_id,
        "write_history": server._write_paid_history,
        "mark_advance_settled": server._mark_advance_settled,
        "ACTIVE_STATUS": server.EmployeeStatus.ACTIVE,
    })
    EP = {(next(iter(r.methods - {"HEAD", "OPTIONS"})), r.path): r.endpoint
          for r in router.routes if getattr(r, "methods", None)}
    await plv.ensure_indexes(db)
    await reset_db()
    pause(False)

    print("\n== A. Entitlement writes are refused while paused ==")
    at(2026, 12, 10)
    e1 = await mkemp("Pause One")
    await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    p = await ep("GET", "/period")(year=2026, month=12, current_user=HR)
    check("A1 generation ran before the pause", p["state"], plv.OPEN)
    check("A2 the credit landed", await bal(e1), 1.0)

    before = await counts()
    pause(True)
    code, msg = await err(ep("POST", "/generate")(body={"year": 2026, "month": 11},
                                                  current_user=HR))
    check("A3 monthly generation is refused while paused", code, 503)
    check("A4 the refusal explains that leave processing continues",
          "approval, rejection and cancellation continue" in msg, True)
    code, _ = await err(ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 12},
                                                              current_user=HR))
    check("A5 supplemental newly-confirmed credit is refused", code, 503)
    code, _ = await err(ep("POST", "/freeze")(body={"year": 2026, "month": 12, "reason": "x"},
                                              current_user=HR))
    check("A6 freeze is refused", code, 503)
    code, _ = await err(ep("POST", "/import/confirm")(year=2026, month=12, reason="r",
                                                      file=None, current_user=HR))
    check("A7 correction import is refused", code, 503)

    pp = await ep("GET", "/period")(year=2026, month=12, current_user=HR)
    check("A8 the period reports the pause", pp["writes_paused"], True)
    check("A9 every mutating action is disabled",
          [pp["can_generate"], pp["can_import"], pp["can_freeze"], pp["can_credit_new"]],
          [False, False, False, False])
    check("A10 download stays available", pp["can_export"], True)
    check("A11 the state itself is unchanged (no forced freeze)", pp["state"], plv.OPEN)
    check("A12 nothing was written or deleted", await counts(), before)

    print("\n== B. Award recovery and lazy expiry are deferred, not lost ==")
    orphan = await mkemp("Orphan Award")
    await db.paid_leave_awards.insert_one({
        "id": str(uuid.uuid4()), "employee_id": orphan["id"], "year": 2026, "month": 11,
        "kind": plv.AWARD_KIND, "source": "generate", "amount": 1.0,
        "created_at": "2026-11-05T10:00:00+05:30"})
    rec = await plv.reconcile_awards(2026, 11, HR)
    check("B1 recovery is paused", [rec["repaired"], rec.get("paused")], [0, True])
    check("B2 the interrupted credit is untouched", await bal(orphan), 0.0)

    stale = await mkemp("Stale Balance", balance=2.0, expiry_year=2026)
    at(2027, 1, 2)
    check("B3 lazy expiry does not post while paused",
          await plv.ensure_year_boundary(stale["id"]), None)
    check("B4 the balance is preserved, not wiped", await bal(stale), 2.0)
    check("B5 no expiry row was written",
          await db.paid_leave_expiry.count_documents({}), 0)

    pause(False)
    rec = await plv.reconcile_awards(2026, 11, HR)
    check("B6 recovery completes once after resume",
          [rec["repaired"], await bal(orphan)], [1, 1.0])
    out = await plv.ensure_year_boundary(stale["id"])
    check("B7 expiry posts on the first read after resume", out["expired"], 2.0)
    check("B8 it posts only once",
          [await plv.ensure_year_boundary(stale["id"]), await bal(stale)], [None, 0.0])

    print("\n== C. Ordinary leave processing continues while paused ==")
    at(2026, 12, 10)
    await reset_db()
    pause(False)
    e2 = await mkemp("Leave Flow")
    await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    check("C1 starting balance", await bal(e2), 1.0)

    pause(True)
    res = await apply_leave(e2, "2026-12-18")
    lv = await db.leaves.find_one({"employee_id": e2["id"]}, {"_id": 0})
    check("C2 an employee can still apply paid leave while paused", await bal(e2), 0.0)
    check("C3 the day is held against the request",
          lv.get("paid_leave_reservation_status"), "reserved")
    await server._release_paid_leave(e2["id"], e2["full_name"], 1.0, HR,
                                     action_type="PAID_LEAVE_CANCELLED", note="cancelled")
    check("C4 cancellation still returns the day", await bal(e2), 1.0)
    bal_before = await bal(e2)
    hist_before = await db.paid_leave_history.count_documents({"employee_id": e2["id"]})
    pause(False)
    check("C5 resuming changes no balance by itself", await bal(e2), bal_before)
    check("C6 the ledger is intact across the pause",
          await db.paid_leave_history.count_documents({"employee_id": e2["id"]}), hist_before)

    pause(False)
    print(f"\n{'ALL PASS' if not FAILED else 'FAILURES'} ({PASSED} checks)"
          + (f" — {FAILED}" if FAILED else ""))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
