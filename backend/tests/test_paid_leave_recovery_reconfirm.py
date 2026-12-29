"""Paid Leave — automatic generation recovery + reconfirmation of the confirmed rules.

Part A: recovery when the server was down at 00:05, when maintenance is on, when a
generation is interrupted, and when HR uses the manual fallback.
Part B: reconfirmation of the December→January advance, fresh January requests before
generation, same-year catch-up, Option A, frozen-month supplemental credit and
previous-year returns.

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
                                           {"_id": 0, "year": 1, "month": 1, "source": 1}).to_list(50)
    return sorted((r["year"], r["month"], r["source"]) for r in rows)


async def apply_leave(emp, start, split="Full Day", paid=True, ltype="Casual"):
    data = server.EmployeeLeaveCreate(leave_type=ltype, leave_split=split, start_date=start,
                                      end_date=start, reason="isolated test",
                                      consider_as_paid_leave=paid)
    return await server.apply_employee_leave(data, {"id": f"u-{emp['id']}", "role": "employee",
                                                    "employee_id": emp["id"],
                                                    "full_name": emp["full_name"]})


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
    pause(False)
    os.environ.pop(plv.AUTO_ENV, None)

    # ===================== A. Automatic generation recovery =====================
    print("\n== A1. The server was unavailable at 00:05 ==")
    await reset_db()
    at(2026, 9, 1, 0, 5)
    a = await mkemp("September Regular", "2026-02-01")
    await plv.run_scheduled_generation()                    # September posted normally
    at(2026, 10, 3, 9, 30)                                  # the 1st was missed entirely
    out = await plv.run_scheduled_generation()
    check("A1a the missed month still generates when the service returns",
          [out.get("skipped"), await bal(a)], [None, 2.0])
    check("A1b it is posted under October's identity with the real posting date",
          [r for r in await awards_of(a)], [(2026, 9, "automatic"), (2026, 10, "automatic")])
    row = await db.paid_leave_history.find_one({"employee_id": a["id"], "month": 10},
                                               {"_id": 0, "changed_at": 1})
    check("A1c the posting date is the recovery date, not a back-dated 1 October",
          str(row["changed_at"])[:10], "2026-10-03")
    check("A1d no earlier month was swept up",
          await db.paid_leave_awards.count_documents({"month": {"$lt": 9}}), 0)
    again = await plv.run_scheduled_generation()
    check("A1e a later tick in the same month adds nothing",
          [again.get("skipped"), await bal(a)], [True, 2.0])

    print("\n== A2. Maintenance active at the scheduled time ==")
    await reset_db()
    at(2026, 11, 1, 0, 5)
    b = await mkemp("November Regular", "2026-02-01")
    pause(True)
    out = await plv.run_scheduled_generation()
    check("A2a the tick stands down while writes are paused",
          [out.get("skipped"), out.get("reason"), await bal(b)],
          [True, "paid-leave writes are paused", 0.0])
    check("A2b no period record was opened",
          await db.paid_leave_periods.count_documents({}), 0)
    pause(False)
    at(2026, 11, 2, 9, 0)
    await plv.run_scheduled_generation()
    check("A2c after the pause is lifted the month generates exactly once",
          [await bal(b), len(await awards_of(b))], [1.0, 1])

    print("\n== A3. Generation interrupted part-way ==")
    await reset_db()
    at(2026, 11, 1, 0, 5)
    c1 = await mkemp("Completed Credit", "2026-02-01")
    c2 = await mkemp("Interrupted Credit", "2026-03-01")
    # c2's award row was written, then the process died before the balance and ledger.
    await db.paid_leave_awards.insert_one({
        "id": str(uuid.uuid4()), "employee_id": c2["id"], "year": 2026, "month": 11,
        "kind": plv.AWARD_KIND, "source": "automatic", "amount": 1.0,
        "created_at": "2026-11-01T00:05:00+05:30"})
    await plv._set_period(2026, 11, {"state": plv.GENERATING,
                                     "generation": {"status": "unresolved", "source": "automatic"}})
    p = await ep("GET", "/period")(year=2026, month=11, current_user=HR)
    check("A3a the month honestly reports the unfinished run",
          [p["state"], p["generation"]["status"]], ["generating", "unresolved"])
    at(2026, 11, 1, 6, 0)
    out = await plv.run_generation(2026, 11, "generate", HR)
    check("A3b the interrupted credit is recovered exactly once",
          [out["recovered"], await bal(c2), len(await awards_of(c2))], [1, 1.0, 1])
    check("A3c the other employee is credited normally in the same run",
          [await bal(c1), out["credited"]], [1.0, 1])
    check("A3d the month is now open, not frozen",
          (await ep("GET", "/period")(year=2026, month=11, current_user=HR))["state"], "open")
    out2 = await plv.reconcile_awards(2026, 11, HR)
    check("A3e a further reconciliation finds nothing to repeat",
          [out2["repaired"], await bal(c2)], [0, 1.0])

    print("\n== A4. Manual fallback and concurrency ==")
    await reset_db()
    at(2026, 12, 1, 9, 0)
    d1 = await mkemp("Manual Fallback", "2026-02-01")
    r = await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    check("A4a HR's manual Generate still works when automation did not run",
          [r["source"], r["credited"], await bal(d1)], ["generate", 1, 1.0])
    out = await plv.run_scheduled_generation()
    check("A4b a late automatic tick after the manual run credits nothing",
          [out.get("skipped"), await bal(d1)], [True, 1.0])
    await reset_db()
    at(2026, 12, 1, 0, 5)
    d2 = await mkemp("Concurrent", "2026-02-01")
    results = await asyncio.gather(plv.run_scheduled_generation(),
                                   plv.run_generation(2026, 12, "generate", HR),
                                   return_exceptions=True)
    ok = [x for x in results if isinstance(x, dict)]
    check("A4c automatic and manual runs together credit exactly once",
          [await bal(d2), len(await awards_of(d2))], [1.0, 1])
    check("A4d at least one of the two runs reported a result", len(ok) >= 1, True)

    # ===================== B. Reconfirmation of the agreed rules =====================
    print("\n== B1. December to January advance ==")
    await reset_db()
    at(2026, 12, 20)
    e1 = await mkemp("December Advance", "2026-01-01", balance=0.0, expiry_year=2026)
    await apply_leave(e1, "2027-01-11")
    check("B1a a full-day January advance may be reserved in December", await bal(e1), -1.0)
    code, _ = await err(apply_leave(e1, "2027-01-12", "First Half"))
    check("B1b the one-day cap is enforced across requests", code, 400)
    at(2027, 1, 1, 0, 5)
    await plv.run_scheduled_generation()
    check("B1c the January credit settles the commitment to zero, once", await bal(e1), 0.0)

    print("\n== B2. December balance cannot fund January ==")
    await reset_db()
    at(2026, 12, 20)
    e2 = await mkemp("December Three", "2026-01-01", balance=3.0, expiry_year=2026)
    await apply_leave(e2, "2027-01-14")
    check("B2a the January day is committed as an advance, not taken from December",
          await bal(e2), 2.0)
    check("B2b the December pot still shows its own three days for December use",
          round(await bal(e2) + 1.0, 1), 3.0)
    # The January allowance is one day in total and it has just been used, so nothing
    # remains. Before the December-balance fix this reported a misleading 1.0, because a
    # positive December balance made the context return its untouched defaults.
    _ctx = await server._advance_paid_context(
        await db.employees.find_one({"id": e2["id"]}, {"_id": 0}),
        "2027-01-14", "2027-01-14", "Full Day")
    check("B2b2 only the one-day January advance is offered and it is already used",
          [_ctx["max"], _ctx["used"], _ctx["remaining"], _ctx["allowed"]], [1.0, 1.0, 0.0, False])
    at(2027, 1, 2)
    check("B2c on 2 January the expired carry is gone and the commitment remains",
          await server._get_paid_balance(e2["id"]), -1.0)
    exp = await db.paid_leave_expiry.find_one({"employee_id": e2["id"]}, {"_id": 0, "expired": 1})
    check("B2c2 the expired amount is the December carry only", round(float(exp["expired"]), 1), 2.0)
    code, _ = await err(apply_leave(e2, "2027-01-20"))
    check("B2d a fresh January request before generation is refused", code, 400)
    at(2027, 1, 6, 0, 5)
    await plv.run_scheduled_generation()
    check("B2d2 the January credit settles the commitment to zero", await bal(e2), 0.0)
    at(2027, 1, 7)
    check("B2e February's advance cannot fund January",
          (await server._advance_paid_context(
              await db.employees.find_one({"id": e2["id"]}, {"_id": 0}),
              "2027-01-20", "2027-01-20", "Full Day"))["applicable"], False)
    check("B2f an independent February advance is still allowed",
          (await server._advance_paid_context(
              await db.employees.find_one({"id": e2["id"]}, {"_id": 0}),
              "2027-02-09", "2027-02-09", "Full Day"))["allowed"], True)

    print("\n== B3. Mandatory same-year catch-up ==")
    await reset_db()
    at(2026, 10, 1, 0, 5)
    f_old = await mkemp("October Regular", "2026-02-01")
    await plv.run_scheduled_generation()
    f_new = await mkemp("Confirmed 15 October", "2026-10-15")
    at(2026, 11, 1, 0, 5)
    out = await plv.run_scheduled_generation()
    check("B3a November settles the missed October credit", out["catchup_credited"], 1)
    check("B3b the employee holds two days under two entitlement months",
          [await bal(f_new), await awards_of(f_new)],
          [2.0, [(2026, 10, "catchup"), (2026, 11, "automatic")]])
    check("B3c the long-standing employee receives only November", await bal(f_old), 2.0)
    await plv.reconcile_awards(2026, 11, HR)
    check("B3d a retry duplicates neither award", await bal(f_new), 2.0)

    print("\n== B4. Option A at the year boundary ==")
    await reset_db()
    at(2026, 12, 1, 0, 5)
    g_old = await mkemp("December Regular", "2026-02-01")
    await plv.run_scheduled_generation()
    g_new = await mkemp("Confirmed 18 December", "2026-12-18")
    at(2027, 1, 1, 0, 5)
    out = await plv.run_scheduled_generation()
    check("B4a January grants only the January credit",
          [out["catchup_credited"], await bal(g_new)], [0, 1.0])
    check("B4b no December award is fabricated", await awards_of(g_new),
          [(2027, 1, "automatic")])
    check("B4c the prior-year balance did not carry", await bal(g_old), 1.0)

    print("\n== B5. Frozen-month supplemental credit ==")
    await reset_db()
    at(2026, 12, 1, 0, 5)
    h_old = await mkemp("Processed Already", "2026-02-01")
    await plv.run_scheduled_generation()
    at(2026, 12, 20)
    await ep("POST", "/freeze")(body={"year": 2026, "month": 12, "reason": "month closed"},
                                current_user=HR)
    h_new = await mkemp("Confirmed 19 December", "2026-12-19")
    p = await ep("GET", "/period")(year=2026, month=12, current_user=HR)
    check("B5a the month is frozen and generation stays blocked",
          [p["state"], p["can_generate"], p["can_import"]], ["frozen", False, False])
    freeze_before = p["freeze"]
    r = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 12},
                                                    current_user=HR)
    check("B5b the newly confirmed employee is still credited in a frozen month",
          [r["credited"], await bal(h_new)], [1, 1.0])
    p = await ep("GET", "/period")(year=2026, month=12, current_user=HR)
    check("B5c the month stays frozen — no reopening and no second freeze",
          [p["state"], p["freeze"] == freeze_before], ["frozen", True])
    check("B5d an already-processed employee is untouched", await bal(h_old), 1.0)
    r2 = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 12},
                                                     current_user=HR)
    check("B5e repeating the action credits nobody twice",
          [r2["credited"], await bal(h_new)], [0, 1.0])

    print("\n== B6. Previous-year return in January ==")
    await reset_db()
    at(2026, 12, 1, 0, 5)
    i1 = await mkemp("December User", "2026-02-01")
    await plv.run_scheduled_generation()
    at(2026, 12, 10)
    await apply_leave(i1, "2026-12-22")
    check("B6a the December day is committed", await bal(i1), 0.0)
    at(2027, 1, 5)
    await server._release_paid_leave(i1["id"], i1["full_name"], 1.0, HR,
                                      action_type="PAID_LEAVE_CANCELLED",
                                      note="December leave cancelled in January",
                                      leave_date="2026-12-22")
    hist = await plv.employee_history(i1["id"], 2026, 12)
    check("B6b the return is recorded against December",
          round(hist["summary"]["returned"], 1), 1.0)
    check("B6c it creates no spendable January balance",
          await server._get_paid_balance(i1["id"]), 0.0)
    jan = await plv.employee_history(i1["id"], 2027, 1)
    check("B6d January shows no credit of its own yet", jan["summary"]["credited"], 0.0)
    at(2027, 1, 6, 0, 5)
    await plv.run_scheduled_generation()
    check("B6e January generation grants exactly one day", await bal(i1), 1.0)

    pause(False)
    print(f"\n{'ALL PASS' if not FAILED else 'FAILURES'} ({PASSED} checks)"
          + (f" — {FAILED}" if FAILED else ""))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
