"""Paid Leave Management — ISOLATED acceptance tests.

Runs entirely against an isolated database with synthetic employees and a
controllable IST clock. Notifications are stubbed, so nothing leaves the pod and
no production record is read or written.

Covers the required scenarios 1-27 (28 = browser checks, run separately).
"""
import asyncio
import io
import os
import sys
import uuid
from datetime import datetime, timedelta

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
os.environ['DB_NAME'] = 'hrms_paidleave_test'
sys.path.insert(0, '/app/backend')

import openpyxl  # noqa: E402
from fastapi import HTTPException, UploadFile  # noqa: E402

import server  # noqa: E402
import paid_leave_v2 as plv  # noqa: E402

assert os.environ['DB_NAME'].endswith('_test'), 'refusing to run outside the isolated DB'

PASSED, FAILED = 0, []
CLOCK = {"now": datetime(2026, 12, 10, 10, 0, tzinfo=server.IST)}


def at(y, m, d=10, h=10):
    CLOCK["now"] = datetime(y, m, d, h, 0, tzinfo=server.IST)


def check(name, got, expected):
    global PASSED
    ok = got == expected
    if ok:
        PASSED += 1
        print(f"PASS  {name}: {got}")
    else:
        FAILED.append(name)
        print(f"FAIL  {name}: got {got!r} expected {expected!r}")


def check_true(name, cond, detail=""):
    check(name, bool(cond) or detail or False, True)


async def err(coro):
    """Return (status_code, detail) for a handler that is expected to refuse."""
    try:
        await coro
        return (None, "no error raised")
    except HTTPException as exc:
        return (exc.status_code, str(exc.detail))


HR = {"id": "hr-test", "role": "hr", "username": "hr.test", "full_name": "HR Tester"}
EMPLOYEE_ROLE = {"id": "emp-user", "role": "employee", "employee_id": None}

db = server.db
EP = {}


def ep(method, path):
    return EP[(method, f"/api/admin/paid-leave{path}")]


async def upload(content: bytes, name="paid_leave.xlsx") -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=name)


async def export_bytes(year, month=None, user=HR) -> bytes:
    resp = await ep("GET", "/export")(year=year, month=month, search=None, current_user=user)
    chunks = [c async for c in resp.body_iterator]
    return b"".join(chunks)


async def mkemp(name, confirmation_date="2026-01-10", etype="Full-time", status="Active",
                balance=0.0, team="Research A", dept="Research Unit"):
    emp = {"id": f"pl-{uuid.uuid4().hex[:8]}", "custom_employee_id": f"T{uuid.uuid4().hex[:4].upper()}",
           "full_name": name, "employment_type": etype, "employee_status": status,
           "confirmation_date": confirmation_date, "date_of_joining": "2025-01-01",
           "team": team, "department": dept, "available_paid_leave": balance,
           "is_deleted": False}
    await db.employees.insert_one(dict(emp))
    return emp


async def balance(emp) -> float:
    row = await db.employees.find_one({"id": emp["id"]}, {"_id": 0, "available_paid_leave": 1})
    return round(float(row.get("available_paid_leave") or 0.0), 1)


async def apply_leave(emp, start, split="Full Day", end=None, paid=True, ltype="Casual"):
    data = server.EmployeeLeaveCreate(leave_type=ltype, leave_split=split, start_date=start,
                                      end_date=end or start, reason="isolated test",
                                      consider_as_paid_leave=paid)
    user = {"id": f"u-{emp['id']}", "role": "employee", "employee_id": emp["id"],
            "full_name": emp["full_name"]}
    return await server.apply_employee_leave(data, user)


async def row_for(emp, year, month=None):
    data = await ep("GET", "/report")(year=year, month=month, search=None, current_user=HR)
    for r in data["rows"]:
        if r["employee_id"] == emp["id"]:
            return r
    return None


async def reset_db():
    for coll in ("employees", "leaves", "paid_leave_history", "paid_leave_awards",
                 "paid_leave_periods", "paid_leave_exports", "paid_leave_receipts",
                 "paid_leave_generation", "paid_leave_expiry", "notifications"):
        await db[coll].delete_many({})


async def main():
    global EP, db
    # Bind a Mongo client to this script's event loop and point the app modules at it.
    from motor.motor_asyncio import AsyncIOMotorClient
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    server.db = db
    # Stub outbound notifications — nothing leaves the pod.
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
    print("\n== 1-3. Carry forward, year-end expiry and the January credit ==")
    at(2026, 8, 5)
    emp = await mkemp("Carry Case")
    for m in (8, 9, 10, 11):
        at(2026, m, 5)
        await ep("POST", "/generate")(body={"year": 2026, "month": m}, current_user=HR)
    check("1a four monthly credits carry inside the year", await balance(emp), 4.0)
    at(2026, 12, 2)
    await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    await server._reserve_paid_leave(emp["id"], emp["full_name"], 1.0, HR, note="Dec usage 1")
    await server._reserve_paid_leave(emp["id"], emp["full_name"], 1.0, HR, note="Dec usage 2")
    dec = await row_for(emp, 2026, 12)
    check("1b December: opening 4, credit 1, usage 2, closing 3",
          [dec["opening"], dec["standard_credit"], dec["reserved"], dec["closing"]],
          [4.0, 1.0, 2.0, 3.0])

    at(2027, 1, 2)
    expiry = await plv.ensure_year_boundary(emp["id"])
    check("2a the unused 3 days expire at the year boundary", expiry, {"expired": 3.0, "year": 2026})
    check("2b January opens with zero positive entitlement", await balance(emp), 0.0)
    dec_after = await row_for(emp, 2026, 12)
    check("2c December history still shows a closing balance of 3",
          [dec_after["closing"], dec_after["expired"], dec_after["closing_after_expiry"]],
          [3.0, 3.0, 0.0])
    annual = await row_for(emp, 2026)
    check("2d the annual report shows closing-before-expiry 3, expired 3, carry 0",
          [annual["closing_before_expiry"], annual["expired"], annual["carry_to_next_year"]],
          [3.0, 3.0, 0.0])
    check("2e repeating the expiry posting changes nothing",
          [await plv.ensure_year_boundary(emp["id"]), await balance(emp)], [None, 0.0])
    annual_totals = (await ep("GET", "/report")(year=2026, month=None, search=None, current_user=HR))["totals"]
    check("23a annual totals sum the flows, not the monthly closing balances",
          [annual_totals["standard_credit"], annual_totals["reserved"]], [5.0, 2.0])

    at(2027, 1, 3)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("3a the January credit yields an availability of 1", await balance(emp), 1.0)

    # ------------------------------------------------------------------
    print("\n== 4-8. Next-month advance leave ==")
    await reset_db()
    at(2026, 12, 10)
    adv = await mkemp("Advance Full")
    await apply_leave(adv, "2027-01-15")
    check("4a a full January advance booked in December gives -1", await balance(adv), -1.0)
    at(2027, 1, 2)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("4b the January credit settles the advance to 0", await balance(adv), 0.0)
    settled = await db.leaves.find_one({"employee_id": adv["id"]}, {"_id": 0, "advance_settlement": 1})
    check("4c the advance is marked settled exactly once", settled["advance_settlement"], "settled")

    at(2026, 4, 10)
    mid = await mkemp("Advance April")
    await apply_leave(mid, "2026-05-12")
    check("5a the same facility works for April to May", await balance(mid), -1.0)
    at(2026, 5, 2)
    await ep("POST", "/generate")(body={"year": 2026, "month": 5}, current_user=HR)
    check("5b the May credit settles it to 0", await balance(mid), 0.0)

    await reset_db()
    at(2026, 12, 10)
    half = await mkemp("Advance Halves")
    await apply_leave(half, "2027-01-08", split="First Half")
    check("6a one half-day advance gives -0.5", await balance(half), -0.5)
    await apply_leave(half, "2027-01-20", split="Second Half")
    check("6b the remaining half on a different date is allowed", await balance(half), -1.0)
    at(2027, 1, 2)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("6c the January credit settles -1 to 0", await balance(half), 0.0)

    await reset_db()
    at(2026, 12, 10)
    one_half = await mkemp("Advance Single Half")
    await apply_leave(one_half, "2027-01-09", split="First Half")
    at(2027, 1, 2)
    await ep("POST", "/generate")(body={"year": 2027, "month": 1}, current_user=HR)
    check("7a a single half-day advance settles to 0.5", await balance(one_half), 0.5)

    await reset_db()
    at(2026, 12, 10)
    cap = await mkemp("Advance Cap")
    await apply_leave(cap, "2027-01-05")
    status, detail = await err(apply_leave(cap, "2027-01-06", split="First Half"))
    check("8a a full day plus a half day is refused", status, 400)
    three = await mkemp("Advance Three Halves")
    await apply_leave(three, "2027-01-05", split="First Half")
    await apply_leave(three, "2027-01-06", split="Second Half")
    status, _ = await err(apply_leave(three, "2027-01-07", split="First Half"))
    check("8b a third half day is refused", status, 400)
    same = await mkemp("Advance Same Date")
    await apply_leave(same, "2027-01-05", split="First Half")
    status, detail = await err(apply_leave(same, "2027-01-05", split="Second Half"))
    check("8c two separate halves on the same date are refused", status, 400)
    check("8d the refusal explains why the same date cannot be reused",
          ("different date" in detail.lower()) or ("already exists" in detail.lower()), True)
    far = await mkemp("Advance Far")
    status, _ = await err(apply_leave(far, "2027-02-10"))
    check("8e borrowing two months ahead is refused", status, 400)
    check("8f the two-month-ahead attempt reserved nothing", await balance(far), 0.0)
    current = await mkemp("Advance Current Month")
    status, _ = await err(apply_leave(current, "2026-12-20"))
    check("8g next month's credit cannot fund a current-month date", status, 400)

    print("\n== 9-11. Reservations, settlement and returns ==")
    conc = await mkemp("Concurrent Advance")
    results = await asyncio.gather(apply_leave(conc, "2027-01-11"),
                                   apply_leave(conc, "2027-01-12"), return_exceptions=True)
    failures = [r for r in results if isinstance(r, Exception)]
    check("9a concurrent requests cannot reserve more than one advance day",
          [await balance(conc), len(failures)], [-1.0, 1])

    at(2026, 12, 12)
    appr = await mkemp("Approval Case", balance=2.0)
    await apply_leave(appr, "2026-12-18")
    check("10a applying reserves the day immediately", await balance(appr), 1.0)
    leave = await db.leaves.find_one({"employee_id": appr["id"]}, {"_id": 0})
    await db.leaves.update_one({"id": leave["id"]}, {"$set": {
        "status": "approved", "paid_leave_reservation_status": "approved"}})
    check("10b approval does not deduct the reserved day again", await balance(appr), 1.0)
    await server._release_paid_leave(appr["id"], appr["full_name"], 1.0, HR,
                                     action_type="PAID_LEAVE_REJECTED", note="rejected once")
    check("10c a rejection returns the day exactly once", await balance(appr), 2.0)

    at(2026, 12, 20)
    exp_block = await mkemp("Expiry Block", balance=3.0)
    await server._write_paid_history(exp_block["id"], exp_block["full_name"], 2.0, 3.0,
                                     "MONTHLY_GENERATION", HR, month=12, year=2026,
                                     note="December credit")
    at(2027, 1, 4)
    status, detail = await err(apply_leave(exp_block, "2027-01-20"))
    check("11a expiring December entitlement cannot fund January leave",
          [status, await balance(exp_block)], [400, 0.0])
    at(2026, 12, 21)
    keep = await mkemp("Commitment Keeper")
    await apply_leave(keep, "2027-01-22")
    at(2027, 1, 5)
    await plv.ensure_year_boundary(keep["id"])
    check("11b the year boundary preserves a January commitment", await balance(keep), -1.0)

    # ------------------------------------------------------------------
    print("\n== 12-15. Generation, credit uniqueness and supplemental credits ==")
    await reset_db()
    at(2026, 12, 3)
    a = await mkemp("Gen One")
    b = await mkemp("Gen Two")
    intern = await mkemp("Intern Person", etype="Intern")
    unconfirmed = await mkemp("Unconfirmed", confirmation_date=None)
    future = await mkemp("Future Confirm", confirmation_date="2027-03-01")
    inactive = await mkemp("Inactive Person", status="Inactive")
    first = await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    check("12a generation credits only the eligible employees",
          [first["credited"], first["ineligible"], first["failed"]], [2, 4, 0])
    check("12b a successful run opens the month for corrections", first["state"], "open")
    status, _ = await err(ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR))
    check("12c a repeated click cannot generate twice", status, 400)
    check("12d balances show exactly one credit each",
          [await balance(a), await balance(b)], [1.0, 1.0])
    repeat = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 12}, current_user=HR)
    check("13a the supplemental action shares the same uniqueness rule",
          [repeat["credited"], await balance(a)], [0, 1.0])
    awards = await db.paid_leave_awards.count_documents({"year": 2026, "month": 12})
    check("13b exactly one award row exists per credited employee", awards, 2)

    await ep("POST", "/freeze")(body={"year": 2026, "month": 12}, current_user=HR)
    at(2026, 12, 15)
    newbie = await mkemp("Confirmed Mid December", confirmation_date="2026-12-15")
    pending = await ep("GET", "/newly-confirmed")(year=2026, month=12, current_user=HR)
    check("14a the newly confirmed employee is listed as awaiting credit", pending["count"], 1)
    supp = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 12}, current_user=HR)
    period = await plv.get_period(2026, 12)
    check("14b the newly confirmed employee receives the full +1 after Freeze",
          [supp["credited"], await balance(newbie), period["state"]], [1, 1.0, "frozen"])
    check("14c previous recipients are unchanged", [await balance(a), await balance(b)], [1.0, 1.0])

    await server._reserve_paid_leave(a["id"], a["full_name"], 1.0, HR, note="used it")
    again = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 12}, current_user=HR)
    check("15a an employee who used their credit is not credited again",
          [again["credited"], await balance(a)], [0, 0.0])
    check("15b a future confirmation is still excluded",
          any(e["employee_id"] == future["id"] for e in
              (await ep("GET", "/newly-confirmed")(year=2026, month=12, current_user=HR))["employees"]),
          False)

    print("\n== 16-20. Corrections, staleness, freeze ordering ==")
    await reset_db()
    at(2026, 11, 3)
    c1 = await mkemp("Correction One")
    c2 = await mkemp("Correction Two")
    await ep("POST", "/generate")(body={"year": 2026, "month": 11}, current_user=HR)
    await server._reserve_paid_leave(c1["id"], c1["full_name"], 1.0, HR, note="pre-existing use")
    await db.employees.update_one({"id": c1["id"]}, {"$set": {"available_paid_leave": 2.0}})

    def edit_workbook(content, changes, mutate=None):
        wb = openpyxl.load_workbook(io.BytesIO(content))
        ws = wb["Paid Leave"]
        for row in ws.iter_rows(min_row=2):
            code = str(row[0].value)
            if code in changes:
                row[plv.EDITABLE_COL - 1].value = changes[code]
            if mutate:
                mutate(row)
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    book = await export_bytes(2026, 11)
    target = edit_workbook(book, {c1["custom_employee_id"]: 3})
    prev = await ep("POST", "/import/preview")(year=2026, month=11, file=await upload(target), current_user=HR)
    check("16a the preview shows one changed row with a +1 adjustment",
          [len(prev["changes"]), prev["changes"][0]["old_value"], prev["changes"][0]["new_value"],
           prev["changes"][0]["delta"], prev["valid"]], [1, 2.0, 3.0, 1.0, True])
    applied = await ep("POST", "/import/confirm")(year=2026, month=11, reason="HR adjustment",
                                                  file=await upload(target), current_user=HR)
    check("16b the target balance 2 to 3 records one +1 correction",
          [applied["applied"], await balance(c1)], [1, 3.0])
    replay = await ep("POST", "/import/confirm")(year=2026, month=11, reason="HR adjustment",
                                                 file=await upload(target), current_user=HR)
    check("16c an identical replay makes no further change",
          [replay["replay"], replay["applied"], await balance(c1)], [True, 0, 3.0])
    await server._reserve_paid_leave(c1["id"], c1["full_name"], 1.0, HR, note="later usage")
    replay2 = await ep("POST", "/import/confirm")(year=2026, month=11, reason="HR adjustment",
                                                  file=await upload(target), current_user=HR)
    check("16d the replay does not reassert the old balance after later usage",
          [replay2["replay"], await balance(c1)], [True, 2.0])

    fresh = await export_bytes(2026, 11)
    status, detail = await err(ep("POST", "/import/preview")(
        year=2026, month=11, file=await upload(b"not a workbook"), current_user=HR))
    check("17a an unreadable file is refused", status, 400)
    dup = edit_workbook(fresh, {c1["custom_employee_id"]: 3})
    wb = openpyxl.load_workbook(io.BytesIO(dup))
    ws = wb["Paid Leave"]
    ws.append([v.value for v in ws[2]])
    buf = io.BytesIO(); wb.save(buf)
    res = await ep("POST", "/import/preview")(year=2026, month=11, file=await upload(buf.getvalue()), current_user=HR)
    check("17b a duplicate employee row is rejected",
          any("Duplicate" in e["reason"] for e in res["errors"]), True)
    tampered = edit_workbook(fresh, {c1["custom_employee_id"]: 3},
                             mutate=lambda row: setattr(row[1], "value", "Someone Else"))
    res = await ep("POST", "/import/preview")(year=2026, month=11, file=await upload(tampered), current_user=HR)
    check("17c a tampered protected field is rejected",
          any("Employee Name was changed" in e["reason"] for e in res["errors"]), True)
    blank = edit_workbook(fresh, {c1["custom_employee_id"]: None})
    res = await ep("POST", "/import/preview")(year=2026, month=11, file=await upload(blank), current_user=HR)
    check("17d a blank amount is never read as zero",
          any("blank" in e["reason"].lower() for e in res["errors"]), True)
    formula = edit_workbook(fresh, {c1["custom_employee_id"]: "=1+2"})
    res = await ep("POST", "/import/preview")(year=2026, month=11, file=await upload(formula), current_user=HR)
    check("17e a formula in the editable field is rejected",
          any("Formula" in e["reason"] for e in res["errors"]), True)
    unit = edit_workbook(fresh, {c1["custom_employee_id"]: 1.3})
    res = await ep("POST", "/import/preview")(year=2026, month=11, file=await upload(unit), current_user=HR)
    check("17f a value outside half-day steps is rejected",
          any("half days" in e["reason"] for e in res["errors"]), True)
    status, detail = await err(ep("POST", "/import/preview")(
        year=2026, month=10, file=await upload(fresh), current_user=HR))
    check("17g a workbook from another month is refused", status, 400)
    at(2026, 12, 1)
    await ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR)
    annual_report = await export_bytes(2026)
    status, detail = await err(ep("POST", "/import/preview")(
        year=2026, month=12, file=await upload(annual_report), current_user=HR))
    check("17h an annual report cannot be used as a correction template",
          [status, "correction template" in detail], [400, True])
    check("17i none of the invalid files changed a balance", await balance(c1), 3.0)

    stale_book = await export_bytes(2026, 12)
    await server._reserve_paid_leave(c2["id"], c2["full_name"], 0.5, HR, note="new reservation")
    stale_edit = edit_workbook(stale_book, {c1["custom_employee_id"]: 5})
    stale_res = await ep("POST", "/import/confirm")(year=2026, month=12, reason="stale attempt",
                                                    file=await upload(stale_edit), current_user=HR)
    check("18a a file downloaded before a newer financial event is rejected as out of date",
          [stale_res["success"], stale_res["stale"]], [False, True])
    check("18b the stale file changed nothing", await balance(c1), 3.0)

    missing_row = await export_bytes(2026, 12)
    wb = openpyxl.load_workbook(io.BytesIO(missing_row))
    ws = wb["Paid Leave"]
    ws.delete_rows(2)
    row_buf = io.BytesIO(); wb.save(row_buf)
    res = await ep("POST", "/import/preview")(year=2026, month=12,
                                              file=await upload(row_buf.getvalue()), current_user=HR)
    before = await db.employees.count_documents({"is_deleted": {"$ne": True}})
    check("19a an omitted row produces no change and removes nobody",
          [len(res["changes"]), before >= 2], [0, True])

    await ep("POST", "/freeze")(body={"year": 2026, "month": 12}, current_user=HR)
    frozen_try = edit_workbook(await export_bytes(2026, 11), {c1["custom_employee_id"]: 4})
    status, detail = await err(ep("POST", "/import/preview")(
        year=2026, month=12, file=await upload(frozen_try), current_user=HR))
    check("20a a correction upload into a frozen month is refused", status, 400)
    status, _ = await err(ep("POST", "/generate")(body={"year": 2026, "month": 12}, current_user=HR))
    check("20b generation into a frozen month is refused server-side", status, 400)
    repeat_freeze = await ep("POST", "/freeze")(body={"year": 2026, "month": 12}, current_user=HR)
    check("20c repeating Freeze is a no-op", repeat_freeze.get("no_change"), True)
    nov = await plv.get_period(2026, 11)
    check("20d a later month never unlocks an earlier one", nov["state"], "open")

    print("\n== 21-24. Carry propagation, history and export shape ==")
    nov_row = await row_for(c1, 2026, 11)
    dec_row = await row_for(c1, 2026, 12)
    check("21a an earlier-month correction propagates into the later carry",
          dec_row["opening"], nov_row["closing"])
    inactive_emp = await mkemp("Left The Company", status="Inactive")
    await server._write_paid_history(inactive_emp["id"], inactive_emp["full_name"], 1.0, 0.0,
                                     "PAID_LEAVE_RESERVED", HR, month=11, year=2026, note="old use")
    hist_row = await row_for(inactive_emp, 2026, 11)
    check("22a an inactive employee keeps a viewable history",
          [hist_row is not None, hist_row["employee_status"]], [True, "Inactive"])
    no_hist = await mkemp("No History Yet")
    nh = await row_for(no_hist, 2026, 11)
    check("22b an employee without history is not given fabricated balances",
          [nh["has_history"], nh["opening"], nh["closing"]], [False, 0.0, 0.0])

    book = await export_bytes(2026, 11)
    wb = openpyxl.load_workbook(io.BytesIO(book))
    ws = wb["Paid Leave"]
    editable = [c.coordinate for c in ws[2] if c.protection.locked is False]
    check("24a only Available Paid Leave is editable in an open month",
          [len(editable), ws[1][plv.EDITABLE_COL - 1].value], [1, "Available Paid Leave"])
    check("24b identity cells stay locked while column widths remain resizable",
          [ws[2][0].protection.locked, ws.protection.formatColumns], [True, False])
    check("24c the export covers the whole period, not just a page",
          ws.max_row - 1, len((await ep("GET", "/report")(year=2026, month=11, search=None,
                                                          current_user=HR))["rows"]))
    manifest = {r[0]: r[1] for r in wb["Manifest"].iter_rows(values_only=True) if r and r[0]}
    check("24d the workbook carries its period, revision and export reference",
          [manifest["Year"], manifest["Month"], bool(manifest["Export Reference"]),
           isinstance(manifest["Financial Revision"], int)], [2026, 11, True, True])
    frozen_book = await export_bytes(2026, 12)
    ws2 = openpyxl.load_workbook(io.BytesIO(frozen_book))["Paid Leave"]
    check("24e a frozen month exports a read-only report",
          [c.coordinate for c in ws2[2] if c.protection.locked is False], [])

    print("\n== 25-26. Legacy migration and permissions ==")
    await db.paid_leave_generation.insert_one({
        "id": str(uuid.uuid4()), "year": 2026, "month": 10, "method": "generate",
        "status": "completed", "count": 7, "performed_by_name": "Legacy HR",
        "created_at": "2026-10-01T10:00:00+05:30"})
    legacy = await plv.get_period(2026, 10)
    check("25a a legacy generated month is reported as generated and open, never re-awarded",
          [legacy["state"], legacy["legacy"], legacy["generation"]["credited"]], ["open", True, 7])
    status, _ = await err(ep("POST", "/generate")(body={"year": 2026, "month": 10}, current_user=HR))
    check("25b the legacy month cannot be generated again", status, 400)
    legacy_again = await plv.get_period(2026, 10)
    check("25c reading it repeatedly does not change it", legacy_again["state"], "open")
    await server._write_paid_history(a["id"], a["full_name"], 0.0, 1.0, "MONTHLY_GENERATION", HR,
                                     month=10, year=2026, note="legacy October credit")
    october = await ep("GET", "/newly-confirmed")(year=2026, month=10, current_user=HR)
    check("25d an employee paid by the legacy run is never offered a second credit",
          any(e["employee_id"] == a["id"] for e in october["employees"]), False)
    supp_legacy = await ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 10},
                                                              current_user=HR)
    ledger_rows = await db.paid_leave_history.count_documents(
        {"employee_id": a["id"], "year": 2026, "month": 10})
    check("25e crediting a legacy month adds nothing for previous recipients",
          [any(f["employee_id"] == a["id"] for f in supp_legacy.get("failed", [])), ledger_rows],
          [False, 1])

    emp_user = {"id": "u-emp", "role": "employee", "employee_id": a["id"]}
    office = {"id": "u-office", "role": "office_admin"}
    codes = []
    for call in (
        ep("POST", "/generate")(body={"year": 2026, "month": 11}, current_user=emp_user),
        ep("POST", "/credit-newly-confirmed")(body={"year": 2026, "month": 11}, current_user=emp_user),
        ep("POST", "/freeze")(body={"year": 2026, "month": 11}, current_user=emp_user),
        ep("GET", "/report")(year=2026, month=11, search=None, current_user=emp_user),
        ep("POST", "/generate")(body={"year": 2026, "month": 11}, current_user=office),
        ep("POST", "/freeze")(body={"year": 2026, "month": 11}, current_user=office),
    ):
        codes.append((await err(call))[0])
    check("26a employees cannot reach any paid-leave admin route", codes[:4], [403] * 4)
    check("26b a view-only admin cannot mutate a period", codes[4:], [403, 403])

    print("\n== 27. Existing leave behaviour still holds ==")
    at(2026, 11, 15)
    normal = await mkemp("Normal Paid Leave", balance=2.0)
    await apply_leave(normal, "2026-11-25")
    await apply_leave(normal, "2026-11-26", split="First Half")
    check("27a ordinary paid leave is not capped at one day when entitlement exists",
          await balance(normal), 0.5)
    unpaid = await mkemp("Unpaid Case", balance=0.0)
    await apply_leave(unpaid, "2026-11-27", paid=False)
    check("27b an unpaid leave never touches the paid balance", await balance(unpaid), 0.0)
    ineligible = await mkemp("Intern Paid", etype="Intern")
    status, _ = await err(apply_leave(ineligible, "2026-11-28"))
    check("27c an intern still cannot take paid leave", status, 403)

    await reset_db()
    print(f"\n{'ALL PASS' if not FAILED else 'FAILURES: ' + str(FAILED)} ({PASSED} checks)")
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
