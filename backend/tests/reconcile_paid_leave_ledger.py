"""READ-ONLY reconciliation of recent paid_leave_history entries.

Issues find/count queries only. It never imports server.py, never calls an API
handler, and therefore cannot trigger lazy year-end expiry or any write.
"""
import asyncio
import os
import sys
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 14


async def main():
    url = os.environ['MONGO_URL']
    name = os.environ['DB_NAME']
    cli = AsyncIOMotorClient(url)
    db = cli[name]
    print(f"Database : {name}")
    print(f"Cluster  : {url.split('@')[-1].split('/')[0]}")
    print("Mode     : READ ONLY (find/count only, no handler invoked)\n")

    total = await db.paid_leave_history.count_documents({})
    print(f"paid_leave_history total rows: {total}\n")

    rows = await db.paid_leave_history.find({}, {"_id": 0}).sort("changed_at", -1).to_list(LIMIT)
    rows.reverse()

    users = {u['id']: u for u in await db.users.find(
        {}, {"_id": 0, "id": 1, "username": 1, "full_name": 1, "role": 1}).to_list(5000)}

    for i, r in enumerate(rows, 1):
        eid = r.get('employee_id')
        emp = await db.employees.find_one({"id": eid}, {"_id": 0, "employee_code": 1, "full_name": 1,
                                                        "status": 1, "employment_type": 1,
                                                        "available_paid_leave": 1})
        actor_id = r.get('changed_by')
        actor = users.get(actor_id)
        # Which leave request, if any, sits on this timestamp for this employee
        lv = None
        if (r.get('action_type') or '').startswith('PAID_LEAVE_') and 'ADVANCE' not in (r.get('action_type') or ''):
            pass
        cand = await db.leave_requests.find(
            {"employee_id": eid, "consider_as_paid_leave": True},
            {"_id": 0, "id": 1, "status": 1, "start_date": 1, "end_date": 1, "applied_at": 1,
             "created_at": 1, "paid_leave_reservation_status": 1, "leave_type": 1}
        ).sort("created_at", -1).to_list(10)
        ts = (r.get('changed_at') or '')[:19]
        for c in cand:
            ca = str(c.get('created_at') or c.get('applied_at') or '')[:19]
            if ca and abs_sec(ca, ts) is not None and abs_sec(ca, ts) <= 180:
                lv = c
                break
        print(f"[{i}] ledger id   : {r.get('id')}")
        print(f"    changed_at  : {r.get('changed_at')}")
        print(f"    operation   : {r.get('action_type')}  ({r.get('previous_balance')} -> {r.get('new_balance')}, delta {r.get('change_amount')})")
        print(f"    employee    : {eid} / {(emp or {}).get('employee_code')} / {r.get('emp_name')} "
              f"[{(emp or {}).get('status')} {(emp or {}).get('employment_type')}] now={(emp or {}).get('available_paid_leave')}")
        print(f"    actor       : {actor_id} -> {(actor or {}).get('username')} role={(actor or {}).get('role')} "
              f"(ledger name: {r.get('changed_by_name')})")
        print(f"    note/period : {r.get('note')} | {r.get('month')}/{r.get('year')}")
        if lv:
            print(f"    source req  : leave {lv.get('id')} {lv.get('start_date')}..{lv.get('end_date')} "
                  f"status={lv.get('status')} reservation={lv.get('paid_leave_reservation_status')}")
        else:
            print(f"    source req  : no paid leave_request within 3 min of this timestamp")
        print()

    # Is the employee a synthetic/test record?
    codes = sorted({(await db.employees.find_one({"id": r.get('employee_id')}, {"_id": 0, "employee_code": 1}) or {}).get('employee_code')
                    for r in rows})
    print(f"distinct employee codes in window: {codes}")
    print(f"PLV2 structures -> periods:{await db.paid_leave_periods.count_documents({})} "
          f"awards:{await db.paid_leave_awards.count_documents({})} "
          f"expiry:{await db.paid_leave_expiry.count_documents({})} "
          f"exports:{await db.paid_leave_exports.count_documents({})} "
          f"receipts:{await db.paid_leave_import_receipts.count_documents({})}")
    cli.close()


def abs_sec(a, b):
    from datetime import datetime
    try:
        da = datetime.fromisoformat(a)
        dbb = datetime.fromisoformat(b)
        return abs((da - dbb).total_seconds())
    except Exception:
        return None


asyncio.run(main())
