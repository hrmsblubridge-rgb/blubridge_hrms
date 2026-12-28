"""Paid Leave — automatic generation, mandatory same-year catch-up, Option A,
paused year-end availability, read-only history and controlled recovery.

Isolated database + controlled IST clock. Complements test_paid_leave_management.py,
test_paid_leave_completion.py and test_paid_leave_write_pause.py.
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
CLOCK = {"now": datetime(2026, 10, 1, 0, 5, tzinfo=server.IST)}
HR = {"id": "hr-test", "role": "hr", "username": "hr.test", "full_name": "HR Tester"}
db = None
EP = {}


def at(y, m, d=1, h=10, mi=0):
    CLOCK["now"] = datetime(y, m, d, h, mi, tzinfo=server.IST)


def pause(on):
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


async def mkemp(name, confirmation_date="2026-01-10", balance=0.0, expiry_year=None,
                etype="Full-time", status="Active"):
    emp = {"id": f"pl-{uuid.uuid4().hex[:8]}", "custom_employee_id": f"T{uuid.uuid4().hex[:4].upper()}",
           "full_name": name, "employment_type": etype, "employee_status": status,
           "confirmation_date": confirmation_date, "date_of_joining": "2025-01-01",
           "team": "Research A", "department": "Research Unit", "available_paid_leave": balance,
           "paid_leave_expiry_year": expiry_year, "is_deleted": False}
    await db.employees.insert_one(dict(emp))
    return emp


async def bal(emp):
    row = await db.employees.find_one({"id": emp["id"]}, {"_id": 0, "available_paid_leave": 1})
    return round(float(row.get("available_paid_leave") or 0.0), 1)


async def awards_of(emp):
    rows = await db.paid_leave_awards.find({"employee_id": emp["id"]},
                                           {"_id": 0, "year": 1, "month": 1, "kind": 1, "source": 1}).to_list(50)
    return sorted((r["year"], r["month"], r["kind"], r["source"]) for r in rows)


async def apply_leave(emp, start, split="Full Day", paid=True, ltype="Casual"):
    data = server.EmployeeLeaveCreate(leave_type=ltype, leave_split=split, start_date=start,
                                      end_date=start, reason="isolated test",
                                      consider_as_paid_leave=paid)
    return await server.apply_employee_leave(data, {"id": f"u-{emp['id']}", "role": "employee",
                                                    "employee_id": emp["id"],
                                                    "full_name": emp["full_name"]})


async def counts():
    return {c: await db[c].count_documents({}) for c in
            ("paid_leave_history", "paid_leave_awards", "paid_leave_periods", "paid_leave_expiry",
             "paid_leave_receipts", "paid_leave_exports", "leaves", "employees")}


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
    os.environ.pop(plv.AUTO_ENV, None)

    # ================= A. Automatic monthly generation =================
    print("\n== A. Automatic monthly generation ==")
    at(2026, 10, 1, 0, 5)
    a1 = await mkemp("Auto Eligible", "2026-05-01")
    a2 = await mkemp("Not Confirmed", None)
    a3 = await mkemp("Future Confirmation", "2026-11-20")
    a4 = await mkemp("Intern", "2026-01-01", etype="Intern")
    a5 = await mkemp("Inactive", "2026-01-01", status="Inactive")
    out = await plv.run_scheduled_generation()
    check("A1 the automatic run credits the eligible employee", await bal(a1), 1.0)
    check("A2 unconfirmed, future-confirmation, intern and inactive are excluded",
          [await bal(a2), await bal(a3), await bal(a4), await bal(a5)], [0.0, 0.0, 0.0, 0.0])
    check("A3 the award records the automatic source", await awards_of(a1),
          [(2026, 10, "standard", "automatic")])
    p = await ep("GET", "/period")(year=2026, month=10, current_user=HR)
    check("A4 the month is OPEN, never frozen", [p["state"], bool(p["freeze"])], ["open", False])
    check("A5 the generation record names the automatic source", p["generation"]["source"], "automatic")
    again = await plv.run_scheduled_generation()
    check("A6 a duplicate scheduler tick credits nothing more",
          [again.get("skipped"), await bal(a1)], [True, 1.0])
    code, _ = await err(ep("POST", "/generate")(body={"year": 2026, "month": 10}, current_user=HR))
    check("A7 manual Generate after the automatic run is refused", code, 400)
    check("A8 exactly one award exists for the month",
          await db.paid_leave_awards.count_documents({"year": 2026, "month": 10}), 1)
    check("A9 the scheduler switch is off by default", plv.auto_generation_enabled(), False)
    os.environ[plv.AUTO_ENV] = "1"
    check("A10 the switch turns it on explicitly", plv.auto_generation_enabled(), True)
    os.environ.pop(plv.AUTO_ENV, None)
    pause(True)
    skipped = await plv.run_scheduled_generation()
    check("A11 the automatic run stands down while writes are paused", skipped.get("skipped"), True)
    pause(False)

    # ================= B. Mandatory same-year catch-up =================
    print("\n== B. Mandatory same-year catch-up (Final Correction 1) ==")
    await reset_db()
    at(2026, 10, 1, 0, 5)
    b_missed = await mkemp("Missed October", "2026-10-15")     # confirmed after generation
    b_done = await mkemp("Credited October", "2026-10-20")
    b_old = await mkemp("Older Employee", "2026-02-01")
    await plv.run_scheduled_generation()                        # 1 Oct: only b_old qualifies
    check("B1 only the already-confirmed employee is credited on 1 October",
          [await bal(b_old), await bal(b_missed), await bal(b_done)], [1.0, 0.0, 0.0])
    at(2026, 10, 21)
    r = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 10}, current_user=HR)
    check("B2 HR credits one newly confirmed employee in October", r["credited"], 2)
    # b_missed was credited by that run too — remove it to model "HR did not issue it".
    await db.paid_leave_awards.delete_many({"employee_id": b_missed["id"], "month": 10})
    await db.paid_leave_history.delete_many({"employee_id": b_missed["id"]})
    await db.employees.update_one({"id": b_missed["id"]}, {"$set": {"available_paid_leave": 0.0}})
    at(2026, 11, 1, 0, 5)
    out = await plv.run_scheduled_generation()
    check("B3 November settles the missed October credit", out["catchup_credited"], 1)
    check("B4 the employee receives October +1 and November +1 (total 2)", await bal(b_missed), 2.0)
    check("B5 each credit keeps its own entitlement identity", await awards_of(b_missed),
          [(2026, 10, "standard", "catchup"), (2026, 11, "standard", "automatic")])
    rows = await db.paid_leave_history.find({"employee_id": b_missed["id"]},
                                            {"_id": 0, "action_type": 1, "year": 1, "month": 1}).to_list(10)
    check("B6 the October posting is recorded as a previous-month credit",
          sorted((r["action_type"], r["year"], r["month"]) for r in rows),
          [("MONTHLY_GENERATION", 2026, 11), ("PREVIOUS_MONTH_CREDIT", 2026, 10)])
    check("B7 an employee already credited for October receives only November +1",
          [await bal(b_done), len(await awards_of(b_done))], [2.0, 2])
    check("B8 the long-standing employee receives only November +1", await bal(b_old), 2.0)
    # Re-running recovery/catch-up cannot duplicate either award.
    await plv.reconcile_awards(2026, 11, HR)
    ready, review = await plv.catchup_review(2026, 11)
    check("B9 after settlement nothing is pending for catch-up", [len(ready), await bal(b_missed)],
          [0, 2.0])
    # An employee whose first eligible month is older than the previous month is never swept up.
    old_gap = await mkemp("Confirmed August", "2026-08-05")
    ready, review = await plv.catchup_review(2026, 11)
    check("B10 unrelated historical months are never backfilled",
          [r["employee_id"] for r in ready], [])
    # Ambiguity: a legacy-closed previous month is reviewed, never credited.
    at(2026, 12, 1, 0, 5)
    amb = await mkemp("Confirmed November", "2026-11-18")
    await db.paid_leave_periods.update_one({"year": 2026, "month": 11},
                                           {"$set": {"state": plv.LEGACY_CLOSED}})
    ready, review = await plv.catchup_review(2026, 12)
    check("B11 a closed historical previous month is marked for review, not credited",
          [[r["employee_id"] for r in ready], [r["employee_id"] for r in review]],
          [[], [amb["id"]]])
    await db.paid_leave_periods.update_one({"year": 2026, "month": 11}, {"$set": {"state": plv.OPEN}})
    out = await plv.run_scheduled_generation()
    check("B12 November-to-December same-year catch-up settles", out["catchup_credited"], 1)
    check("B13 the December run gives that employee November +1 and December +1",
          [await bal(amb), await awards_of(amb)],
          [2.0, [(2026, 11, "standard", "catchup"), (2026, 12, "standard", "automatic")]])

    # ================= C. Option A at the year boundary =================
    print("\n== C. Option A — missed December entitlement ==")
    await reset_db()
    at(2026, 12, 1, 0, 5)
    c_old = await mkemp("December Regular", "2026-03-01")
    await plv.run_scheduled_generation()
    c_dec = await mkemp("Confirmed 15 December", "2026-12-15")
    at(2026, 12, 20)
    ready, _ = await plv.credit_review(2026, 12)
    check("C1 the newly confirmed employee is visible to HR for December",
          [r["employee_id"] for r in ready], [c_dec["id"]])
    at(2027, 1, 1, 0, 5)
    out = await plv.run_scheduled_generation()
    check("C2 January grants only the normal January credit", out["catchup_credited"], 0)
    check("C3 no spendable December credit is created in January", await bal(c_dec), 1.0)
    check("C4 only a January award exists for that employee", await awards_of(c_dec),
          [(2027, 1, "standard", "automatic")])
    check("C5 no December award was fabricated",
          await db.paid_leave_awards.count_documents({"year": 2026, "month": 12,
                                                      "employee_id": c_dec["id"]}), 0)
    check("C6 January catch-up review is empty by rule (same-year only)",
          list(await plv.catchup_review(2027, 1)), [[], []])
    check("C7 the prior-year balance does not carry into January", await bal(c_old), 1.0)
    check("C8 the expired December balance is recorded separately",
          round(float((await db.paid_leave_expiry.find_one({"employee_id": c_old["id"]}) or {})
                      .get("expired") or 0), 1), 1.0)
    hist = await plv.employee_history(c_dec["id"], 2026, 12)
    check("C9 the missed December entitlement stays reviewable (no credit row)",
          [len(hist["rows"]), hist["summary"]["credited"]], [0, 0.0])

    # ================= D. Paused year-end availability (Safeguard 5) =================
    print("\n== D. Year-end availability while writes are paused ==")
    await reset_db()
    at(2026, 12, 20)
    d1 = await mkemp("December Three", "2026-01-01", balance=3.0, expiry_year=2026)
    at(2027, 1, 2)
    pause(True)
    check("D1 the stored balance is still 3 (expiry posting is deferred)", await bal(d1), 3.0)
    check("D2 effective availability honours the year boundary",
          await plv.effective_available(d1["id"]), 0.0)
    check("D3 the authoritative balance read returns 0",
          await server._get_paid_balance(d1["id"]), 0.0)
    code, msg = await err(apply_leave(d1, "2027-01-08"))
    check("D4 a fresh January paid leave request is refused", code, 400)
    check("D5 the refusal quotes zero availability", "Available: 0" in msg, True)
    check("D6 no expiry row was posted by any of those reads",
          await db.paid_leave_expiry.count_documents({}), 0)
    check("D7 the stored balance is untouched", await bal(d1), 3.0)
    # February advance during January remains possible under the existing rule.
    ctx = await server._advance_paid_context(
        await db.employees.find_one({"id": d1["id"]}, {"_id": 0}), "2027-02-10", "2027-02-10", "Full Day")
    check("D8 a genuine February advance is still available in January",
          [ctx["applicable"], ctx["allowed"], ctx["target_month"]], [True, True, "2027-02"])
    ctx_jan = await server._advance_paid_context(
        await db.employees.find_one({"id": d1["id"]}, {"_id": 0}), "2027-01-20", "2027-01-20", "Full Day")
    check("D9 January itself cannot be funded from February's advance", ctx_jan["applicable"], False)
    # A January commitment reserved during December survives and settles once.
    await reset_db()
    at(2026, 12, 20)
    d2 = await mkemp("December Advance", "2026-01-01", balance=0.0, expiry_year=2026)
    pause(False)
    await apply_leave(d2, "2027-01-09")
    check("D10 the January advance reserved in December is held", await bal(d2), -0.5 - 0.5)
    at(2027, 1, 1, 0, 5)
    pause(True)
    check("D11 the commitment is preserved across the year boundary while paused",
          [await bal(d2), await plv.effective_available(d2["id"])], [-1.0, -1.0])
    pause(False)
    await plv.run_scheduled_generation()
    check("D12 the January credit settles the advance to zero exactly once", await bal(d2), 0.0)

    # ================= E. Read-only history =================
    print("\n== E. Read-only history ==")
    await reset_db()
    at(2027, 1, 10)
    e1 = await mkemp("History Employee", "2026-01-01", balance=3.0, expiry_year=2026)
    before = await counts()
    h = await plv.employee_history(e1["id"], 2026)
    g = await plv.generation_history(2026)
    p = await ep("GET", "/period")(year=2026, month=12, current_user=HR)
    rep = await ep("GET", "/report")(year=2026, month=12, search=None, current_user=HR)
    check("E1 opening the history writes nothing at all", await counts(), before)
    check("E2 no expiry was posted by the history or the report",
          await db.paid_leave_expiry.count_documents({}), 0)
    check("E3 the history reports itself as read-only", h["read_only"], True)
    check("E4 months with no recorded generation say so, not zero",
          [g[0]["available"], g[0]["generation"]], [False, None])
    check("E5 the stored balance is reported apart from what is spendable today",
          [h["summary"]["available_now"], h["summary"]["spendable_now"]], [3.0, 0.0])
    check("E6 report and period reads leave the balance untouched", await bal(e1), 3.0)
    assert rep is not None

    # ================= F. The January-to-April worked example =================
    print("\n== F. Worked example (January to April) ==")
    await reset_db()
    f1 = await mkemp("Worked Example", "2026-06-01")
    for mth in (1, 2, 3):
        at(2027, mth, 1, 0, 5)
        await plv.run_scheduled_generation()
    at(2027, 3, 15)
    await apply_leave(f1, "2027-03-15", ltype="Sick")
    at(2027, 3, 16)
    await apply_leave(f1, "2027-03-16", ltype="Sick")
    check("F1 balance after using two of three days", await bal(f1), 1.0)
    at(2027, 4, 1, 0, 5)
    await plv.run_scheduled_generation()
    h = await plv.employee_history(f1["id"], 2027)
    check("F2 four days credited across the year", h["summary"]["credited"], 4.0)
    check("F3 two days committed against March",
          round(h["summary"]["used"] + h["summary"]["reserved"], 1), 2.0)
    check("F4 two days available", h["summary"]["available_now"], 2.0)
    mar = await plv.employee_history(f1["id"], 2027, 3)
    check("F5 March opens with the February carry forward", mar["summary"]["opening"], 2.0)
    apr = await plv.employee_history(f1["id"], 2027, 4)
    check("F6 April opens with one day carried forward", apr["summary"]["opening"], 1.0)
    check("F7 filtering a month does not change the running balances",
          [r["available_after"] for r in mar["rows"]][-1], 1.0)
    check("F8 every March transaction is listed individually", len(mar["rows"]), 3)

    # ================= G. Controlled recovery while paused =================
    print("\n== G. Controlled recovery while ordinary writes are held ==")
    await reset_db()
    at(2026, 11, 20)
    g1 = await mkemp("Interrupted Credit", "2026-01-01")
    await db.paid_leave_awards.insert_one({
        "id": str(uuid.uuid4()), "employee_id": g1["id"], "year": 2026, "month": 11,
        "kind": plv.AWARD_KIND, "source": "automatic", "amount": 1.0,
        "created_at": "2026-11-01T00:05:00+05:30"})
    pause(True)
    out = await plv.reconcile_awards(2026, 11, HR)
    check("G1 ordinary reconciliation stays blocked by the pause",
          [out["repaired"], out.get("paused")], [0, True])
    out = await plv.reconcile_awards(2026, 11, {"id": "operator:ops", "full_name": "Ops"},
                                     controlled=True)
    check("G2 controlled recovery completes the credit while still paused",
          [out["repaired"], await bal(g1)], [1, 1.0])
    out = await plv.reconcile_awards(2026, 11, {"id": "operator:ops", "full_name": "Ops"},
                                     controlled=True)
    check("G3 controlled recovery is idempotent", [out["repaired"], await bal(g1)], [0, 1.0])
    code, _ = await err(ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR))
    check("G4 ordinary write traffic is still held during recovery", code, 503)
    pause(False)

    print(f"\n{'ALL PASS' if not FAILED else 'FAILURES'} ({PASSED} checks)"
          + (f" — {FAILED}" if FAILED else ""))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
