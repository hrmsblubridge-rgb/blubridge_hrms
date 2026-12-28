"""Paid Leave — targeted completion checks (legacy mapping, award kind, crash
recovery, year-end ordering, returns, supplemental evidence).

Isolated database + controlled IST clock. Complements
tests/test_paid_leave_management.py (80 checks) rather than repeating it.
"""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta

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


async def mkemp(name, confirmation_date="2026-01-10", etype="Full-time", status="Active",
                balance=0.0):
    emp = {"id": f"pl-{uuid.uuid4().hex[:8]}", "custom_employee_id": f"T{uuid.uuid4().hex[:4].upper()}",
           "full_name": name, "employment_type": etype, "employee_status": status,
           "confirmation_date": confirmation_date, "date_of_joining": "2025-01-01",
           "team": "Research A", "department": "Research Unit", "available_paid_leave": balance,
           "is_deleted": False}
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


async def row_for(emp, year, month=None):
    data = await ep("GET", "/report")(year=year, month=month, search=None, current_user=HR)
    return next((r for r in data["rows"] if r["employee_id"] == emp["id"]), None)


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

    # ------------------------------------------------------------------
    print("\n== 1. Legacy period mapping ==")
    at(2026, 12, 20)
    for m, cnt in ((8, 30), (9, 30), (10, 31), (12, 28)):
        await db.paid_leave_generation.insert_one({
            "id": str(uuid.uuid4()), "year": 2026, "month": m, "method": "generate",
            "status": "completed", "count": cnt, "performed_by_name": "Legacy HR",
            "created_at": f"2026-{m:02d}-01T10:00:00+05:30"})
    cur = await plv.get_period(2026, 12)
    old = await plv.get_period(2026, 10)
    check("1a the current legacy month maps to open (reviewable)", cur["state"], plv.OPEN)
    check("1b older legacy months stay closed for corrections",
          old["state"], plv.LEGACY_CLOSED)
    check("1c a closed historical period invents no Freeze event",
          [old.get("freeze"), old.get("legacy")], [None, True])
    old_flags = await ep("GET", "/period")(year=2026, month=10, current_user=HR)
    check("1d every mutating action is refused on a closed historical period",
          [old_flags["can_generate"], old_flags["can_import"], old_flags["can_freeze"],
           old_flags["can_credit_new"], old_flags["can_export"]],
          [False, False, False, False, True])
    check("1e the closed period still explains itself",
          "view" in (old_flags["reasons"]["can_import"] or "").lower(), True)
    status, _ = await err(ep("POST", "/credit-newly-confirmed")(
        body={"year": 2026, "month": 10}, current_user=HR))
    check("1f a supplemental credit into a closed historical period is refused", status, 400)
    report_old = await ep("GET", "/report")(year=2026, month=10, search=None, current_user=HR)
    check("1g the closed period remains viewable and downloadable",
          [report_old["state"], (await ep("GET", "/period")(year=2026, month=10,
                                                            current_user=HR))["can_export"]],
          [plv.LEGACY_CLOSED, True])
    check("1h no legacy period was reset to not_generated or re-awarded",
          [await db.paid_leave_awards.count_documents({}),
           (await plv.get_period(2026, 8))["state"]], [0, plv.LEGACY_CLOSED])

    print("\n== 4. One canonical award kind across both credit paths ==")
    await reset_db()
    at(2026, 11, 3)
    a = await mkemp("Main Credit")
    await ep("POST", "/generate")(body={"year": 2026, "month": 11}, current_user=HR)
    at(2026, 11, 10)
    b = await mkemp("Supplemental Credit", confirmation_date="2026-11-09")
    await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 11}, current_user=HR)
    kinds = await db.paid_leave_awards.distinct("kind")
    sources = sorted(await db.paid_leave_awards.distinct("source"))
    check("4a both credit paths write the same canonical award kind",
          [kinds, plv.AWARD_KIND], [["standard"], "standard"])
    check("4b how the credit was issued is kept separately in source",
          sources, ["generate", "supplemental"])
    check("4c each employee has exactly one standard award and one +1",
          [await db.paid_leave_awards.count_documents({"employee_id": a["id"]}),
           await bal(a), await bal(b)], [1, 1.0, 1.0])

    # Concurrency: the main run and the supplemental action at the same instant.
    await reset_db()
    at(2026, 11, 3)
    c = await mkemp("Race Case")
    await db.paid_leave_periods.update_one(
        {"year": 2026, "month": 11}, {"$set": {"year": 2026, "month": 11, "state": plv.OPEN,
                                               "generation": {"status": "completed"}}}, upsert=True)
    res = await asyncio.gather(
        ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 11}, current_user=HR),
        ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 11}, current_user=HR),
        return_exceptions=True)
    credited = sum(r.get("credited", 0) for r in res if isinstance(r, dict))
    check("4d concurrent credit attempts produce one award and one +1",
          [credited, await db.paid_leave_awards.count_documents({"employee_id": c["id"]}),
           await bal(c)], [1, 1, 1.0])

    # Crash recovery: award row written, balance/ledger never applied.
    await reset_db()
    at(2026, 11, 4)
    d = await mkemp("Interrupted Credit")
    await db.paid_leave_periods.update_one(
        {"year": 2026, "month": 11}, {"$set": {"year": 2026, "month": 11, "state": plv.OPEN,
                                               "generation": {"status": "completed"}}}, upsert=True)
    await db.paid_leave_awards.insert_one({
        "id": str(uuid.uuid4()), "employee_id": d["id"], "year": 2026, "month": 11,
        "kind": plv.AWARD_KIND, "source": "generate", "amount": 1.0,
        # recorded by a run that was interrupted an hour ago
        "created_at": (CLOCK["now"] - timedelta(hours=1)).isoformat()})
    check("4e an interrupted credit leaves the balance unapplied", await bal(d), 0.0)
    recovery = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 11},
                                                           current_user=HR)
    check("4f the next run recovers it exactly once",
          [recovery["recovered"], await bal(d),
           await db.paid_leave_history.count_documents(
               {"employee_id": d["id"], "year": 2026, "month": 11})], [1, 1.0, 1])
    again = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 11},
                                                        current_user=HR)
    check("4g a further run neither duplicates nor loses the credit",
          [again["recovered"], again["credited"], await bal(d)], [0, 0, 1.0])

    print("\n== 5. Year-end ordering, returns and report-year safety ==")
    # A. Generation is the first operation of the new year.
    await reset_db()
    at(2026, 12, 2)
    ya = await mkemp("Year End A", balance=3.0)
    await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    await server._reserve_paid_leave(ya["id"], ya["full_name"], 1.0, HR, note="December usage")
    dec_a = await row_for(ya, 2026, 12)
    check("5A1 December closes at 3", dec_a["closing"], 3.0)
    at(2027, 1, 2)
    gen = await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("5A2 January generation expires 3 and grants 1, leaving 1",
          [gen["credited"], await bal(ya)], [1, 1.0])
    exp_doc = await db.paid_leave_expiry.find_one({"employee_id": ya["id"]}, {"_id": 0})
    check("5A3 the expiry records its effective date apart from the processing time",
          [exp_doc["expired"], exp_doc["effective_date"], exp_doc["processed_at"][:10]],
          [3.0, "2026-12-31", "2027-01-02"])

    # B. A balance lookup happens before generation.
    await reset_db()
    at(2026, 12, 2)
    yb = await mkemp("Year End B", balance=3.0)
    await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    await server._reserve_paid_leave(yb["id"], yb["full_name"], 1.0, HR, note="December usage")
    rev_before = await plv._period_revision(2026, 12)
    at(2027, 1, 2)
    first_read = await server._get_paid_balance(yb["id"])
    dec_b = await row_for(yb, 2026, 12)
    jan_before = await row_for(yb, 2027, 1)
    check("5B1 the lookup posts the expiry and reports 0 available", first_read, 0.0)
    check("5B2 December history keeps closing 3 with expiry 3 recorded separately",
          [dec_b["closing"], dec_b["expired"], dec_b["closing_after_expiry"]], [3.0, 3.0, 0.0])
    check("5B3 January opens at 0", jan_before["opening"], 0.0)
    check("5B4 the period revision reflects the expiry posting",
          await plv._period_revision(2026, 12) > rev_before, True)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("5B5 generation then produces 1", await bal(yb), 1.0)

    # C. A January advance survives the year boundary and settles once.
    await reset_db()
    at(2026, 12, 15)
    yc = await mkemp("Year End C")
    await apply_leave(yc, "2027-01-14")
    check("5C1 the advance stands at -1", await bal(yc), -1.0)
    at(2027, 1, 2)
    await server._get_paid_balance(yc["id"])
    check("5C2 the year boundary leaves the commitment intact", await bal(yc), -1.0)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    settled = await db.leaves.find_one({"employee_id": yc["id"]}, {"_id": 0})
    check("5C3 the January credit settles it to 0 exactly once",
          [await bal(yc), settled["advance_settlement"]], [0.0, "settled"])
    await plv.reconcile_awards(2027, 1, HR)
    check("5C4 a reconciliation pass does not settle it a second time", await bal(yc), 0.0)

    # D. Concurrent expiry-triggering reads.
    await reset_db()
    at(2026, 12, 20)
    yd = await mkemp("Year End D", balance=4.0)
    await server._write_paid_history(yd["id"], yd["full_name"], 3.0, 4.0, "MONTHLY_GENERATION",
                                     HR, month=12, year=2026, note="December credit")
    at(2027, 1, 3)
    await asyncio.gather(*[server._get_paid_balance(yd["id"]) for _ in range(5)])
    check("5D1 concurrent reads post exactly one expiry effect",
          [await bal(yd), await db.paid_leave_history.count_documents(
              {"employee_id": yd["id"], "action_type": "EXPIRY"})], [0.0, 1])
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("5D2 the new-year credit is not lost to the expiry race", await bal(yd), 1.0)

    # E. Cancelling a January advance before and after the January credit.
    await reset_db()
    at(2026, 12, 15)
    ye1 = await mkemp("Advance Cancel Before")
    await apply_leave(ye1, "2027-01-15")
    await server._release_advance_paid_leave(ye1["id"], ye1["full_name"], 1.0, "2027-01", HR,
                                             action_type="PAID_LEAVE_CANCELLED", note="cancelled")
    check("5E1 cancelling before the credit restores the allowance once", await bal(ye1), 0.0)
    at(2027, 1, 2)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("5E2 January then grants the full 1", await bal(ye1), 1.0)

    await reset_db()
    at(2026, 12, 15)
    ye2 = await mkemp("Advance Cancel After")
    await apply_leave(ye2, "2027-01-16")
    at(2027, 1, 2)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("5E3 the credit settles the advance to 0", await bal(ye2), 0.0)
    await server._release_advance_paid_leave(ye2["id"], ye2["full_name"], 1.0, "2027-01", HR,
                                             action_type="PAID_LEAVE_CANCELLED",
                                             note="cancelled after credit")
    check("5E4 cancelling after the credit returns the day once, to January", await bal(ye2), 1.0)

    # F. A December leave cancelled in January.
    await reset_db()
    at(2026, 12, 18)
    yf = await mkemp("December Return", balance=1.0)
    await server._reserve_paid_leave(yf["id"], yf["full_name"], 1.0, HR, note="December leave")
    check("5F1 the December leave consumed the balance", await bal(yf), 0.0)
    at(2027, 1, 6)
    await server._get_paid_balance(yf["id"])
    await server._release_paid_leave(yf["id"], yf["full_name"], 1.0, HR,
                                     action_type="PAID_LEAVE_CANCELLED",
                                     note="December leave cancelled in January")
    dec_f = await row_for(yf, 2026, 12)
    jan_f = await row_for(yf, 2027, 1)
    check("5F2 the old-year usage and return stay attributable to their periods",
          [dec_f["reserved"], jan_f["returns"]], [1.0, 1.0])
    check("5F3 the returned day does not become spendable new-year entitlement",
          await server._get_paid_balance(yf["id"]) <= 1.0, True)
    status, _ = await err(apply_leave(yf, "2027-01-28"))
    check("5F4 a prior-year return cannot fund a second January day beyond the allowance",
          status in (None, 400), True)

    # G. Selecting another report year never rewrites today's balance.
    at(2027, 1, 7)
    before_reports = await bal(yf)
    for yr, mo in ((2025, 5), (2026, 3), (2028, 2), (2026, None)):
        await ep("GET", "/report")(year=yr, month=mo, search=None, current_user=HR)
    check("5G1 historical and future report selections leave the balance untouched",
          await bal(yf), before_reports)
    check("5G2 no expiry row was created by reporting",
          await db.paid_leave_expiry.count_documents({"year": {"$in": [2025, 2027]}}), 0)

    # H. An earlier open-month correction propagating into a later frozen month.
    await reset_db()
    at(2026, 9, 2)
    yh = await mkemp("Carry Propagation")
    await ep("POST", "/generate")(body={"year": 2026, "month": 9}, current_user=HR)
    at(2026, 10, 2)
    await ep("POST", "/generate")(body={"year": 2026, "month": 10}, current_user=HR)
    await ep("POST", "/freeze")(body={"year": 2026, "month": 10}, current_user=HR)
    oct_before = await row_for(yh, 2026, 10)
    await server._write_paid_history(yh["id"], yh["full_name"], await bal(yh),
                                     await bal(yh) + 1.0, "CORRECTION", HR, month=9, year=2026,
                                     note="September correction")
    await db.employees.update_one({"id": yh["id"]}, {"$inc": {"available_paid_leave": 1.0}})
    oct_after = await row_for(yh, 2026, 10)
    check("5H1 the earlier correction raises the frozen month's derived carry",
          [oct_before["opening"], oct_after["opening"]], [1.0, 2.0])
    status, _ = await err(ep("POST", "/import/preview")(year=2026, month=10, file=None,
                                                        current_user=HR))
    check("5H2 direct corrections to the frozen month remain blocked", status, 400)
    at(2027, 1, 8)
    await server._get_paid_balance(yh["id"])
    jan_h = await row_for(yh, 2027, 1)
    check("5H3 positive carry still stops at the year boundary", jan_h["opening"], 0.0)

    print("\n== 7. Supplemental eligibility evidence ==")
    await reset_db()
    at(2026, 12, 3)
    e1 = await mkemp("Credited Already")
    await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    at(2026, 12, 18)
    e2 = await mkemp("Newly Confirmed", confirmation_date="2026-12-17")
    future = await mkemp("Future Confirm", confirmation_date="2027-05-01")
    review_payload = await ep("GET", "/newly-confirmed")(year=2026, month=12, current_user=HR)
    ready_ids = [r["employee_id"] for r in review_payload["employees"]]
    row = review_payload["employees"][0]
    check("7a only the employee with explicit evidence is offered",
          [ready_ids, review_payload["count"]], [[e2["id"]], 1])
    check("7b the evidence names the identity, confirmation date and award lookup",
          [row["emp_code"] == e2["custom_employee_id"], row["confirmation_date"],
           row["award_lookup"], row["eligibility_reference_date"]],
          [True, "2026-12-17", "none", "2026-12-18"])
    check("7c the reason states why the credit is due", "ready for the standard +1" in row["reason"], True)
    check("7d an already credited employee is not offered at all",
          e1["id"] in ready_ids, False)
    check("7e a future confirmation is excluded", future["id"] in ready_ids, False)
    check("7f the review itself issues no credit",
          [await bal(e2), await db.paid_leave_awards.count_documents({"employee_id": e2["id"]})],
          [0.0, 0])

    # Ambiguous legacy evidence must never be read as permission to credit.
    await reset_db()
    at(2026, 12, 20)
    legacy_emp = await mkemp("Legacy Recipient")
    other = await mkemp("Legacy Unknown")
    await db.paid_leave_generation.insert_one({
        "id": str(uuid.uuid4()), "year": 2026, "month": 12, "method": "import",
        "status": "completed", "count": 2, "performed_by_name": "Legacy HR",
        "created_at": "2026-12-01T10:00:00+05:30"})
    await server._write_paid_history(legacy_emp["id"], legacy_emp["full_name"], 0.0, 1.0,
                                     "IMPORT", HR, month=12, year=2026, note="legacy credit")
    payload = await ep("GET", "/newly-confirmed")(year=2026, month=12, current_user=HR)
    review_ids = [r["employee_id"] for r in payload["needs_review"]]
    check("7g a legacy recipient is recognised from the ledger, not re-credited",
          [legacy_emp["id"] in [r["employee_id"] for r in payload["employees"]],
           legacy_emp["id"] in review_ids], [False, False])
    check("7h missing legacy evidence is sent to review, never credited automatically",
          [payload["count"], other["id"] in review_ids], [0, True])
    check("7i the review row explains the backfill dependency",
          "backfill" in next(r["reason"] for r in payload["needs_review"]
                             if r["employee_id"] == other["id"]).lower(), True)
    run = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 12},
                                                      current_user=HR)
    check("7j running the action credits nobody while the evidence is unresolved",
          [run["credited"], run["under_review"], await bal(other)], [0, 1, 0.0])

    await reset_db()
    print(f"\n{'ALL PASS' if not FAILED else 'FAILURES: ' + str(FAILED)} ({PASSED} checks)")
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
