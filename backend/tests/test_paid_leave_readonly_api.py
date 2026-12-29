"""API-level verification of the new read-only Paid Leave screens against the
ISOLATED backend runtime (127.0.0.1:8002 -> hrms_paidleave_test). No production use."""
import asyncio
import os
import sys
import uuid

import httpx
from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

load_dotenv('/app/backend/.env')
sys.path.insert(0, '/app/backend')
BASE = "http://127.0.0.1:8002"
DB = "hrms_paidleave_test"
PASSED, FAILED = 0, []


def check(name, got, expected):
    global PASSED
    if got == expected:
        PASSED += 1
        print(f"PASS  {name}: {got}")
    else:
        FAILED.append(name)
        print(f"FAIL  {name}: got {got!r} expected {expected!r}")


async def main():
    import server
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[DB]
    emp = await db.employees.find_one({"employee_status": "Active", "employment_type": "Full-time"},
                                      {"_id": 0})
    other = await db.employees.find_one({"id": {"$ne": emp["id"]}}, {"_id": 0})
    if not other:
        other = {"id": f"pl-ro-other-{uuid.uuid4().hex[:8]}", "emp_id": "PLRO002",
                 "full_name": "Isolated Second Employee", "employment_type": "Full-time",
                 "employee_status": "Active", "department": "Engineering", "team": "Platform",
                 "designation": "Engineer", "date_of_confirmation": "2025-01-01",
                 "available_paid_leave": 1.0, "is_deleted": False}
        await db.employees.insert_one(dict(other))
    await db.users.delete_many({"username": "emptest"})
    await db.users.insert_one({"id": str(uuid.uuid4()), "username": "emptest",
                               "email": "emptest@example.invalid", "full_name": emp["full_name"],
                               "role": "employee", "employee_id": emp["id"], "is_active": True,
                               "password_hash": server.hash_password("IsolatedTest#2026"),
                               "onboarding_status": "completed", "is_first_login": False,
                               "created_at": server.get_ist_now().isoformat()})
    # The zero-balance case is asserted below, so make it explicit instead of relying on
    # whatever the seeded fixtures happen to hold.
    await db.employees.update_one({"id": emp["id"]}, {"$set": {"available_paid_leave": 0.0}})
    # The employee endpoints sit behind the policy-acknowledgement gate (a Policy module
    # rule, not a Paid Leave one). A real employee has acknowledged their policies, so the
    # fixture records the acknowledgements instead of bypassing the gate.
    for pol in await db.policies.find({}, {"_id": 0}).to_list(100):
        await db.policy_ack_records.update_one(
            {"policy_id": pol["id"], "employee_id": emp["id"],
             "policy_version_id": pol.get("current_version_id")},
            {"$set": {"policy_id": pol["id"], "employee_id": emp["id"],
                      "policy_version_id": pol.get("current_version_id"),
                      "policy_version": pol.get("version"),
                      "acknowledged_at": server.get_ist_now().isoformat()}}, upsert=True)
        await db.policy_acknowledgements.update_one(
            {"policy_id": pol["id"], "employee_id": emp["id"]},
            {"$set": {"policy_id": pol["id"], "employee_id": emp["id"],
                      "policy_version": pol.get("version"),
                      "policy_content_hash": pol.get("current_content_hash"),
                      "acknowledged_at": server.get_ist_now().isoformat()}}, upsert=True)

    colls = ("paid_leave_history", "paid_leave_awards", "paid_leave_periods", "paid_leave_expiry",
             "paid_leave_exports", "paid_leave_receipts", "leaves")
    before = {c: await db[c].count_documents({}) for c in colls}

    async with httpx.AsyncClient(base_url=BASE, timeout=60) as cli:
        hr = (await cli.post("/api/auth/login", json={"username": "hrtest",
                                                      "password": "IsolatedTest#2026"})).json()["token"]
        ee = (await cli.post("/api/auth/login", json={"username": "emptest",
                                                      "password": "IsolatedTest#2026"})).json()["token"]
        H = {"Authorization": f"Bearer {hr}"}
        E = {"Authorization": f"Bearer {ee}"}

        r = await cli.get("/api/admin/paid-leave/balances", headers=H, params={"status": "active"})
        rows = r.json()
        check("1 HR balances list responds", r.status_code, 200)
        check("2 every row carries the new columns",
              all({"emp_code", "department", "team", "confirmation_date", "employee_status",
                   "available_paid_leave"} <= set(x) for x in rows), True)
        check("3 eligible employees with a zero balance are included",
              any(x["available_paid_leave"] == 0.0 for x in rows), True)
        r2 = await cli.get("/api/admin/paid-leave/balances", headers=H,
                           params={"status": "active", "search": emp["full_name"][:4]})
        check("4 the search filter narrows the complete dataset", len(r2.json()) <= len(rows), True)

        r = await cli.get("/api/admin/paid-leave/generation-history", headers=H, params={"year": 2026})
        g = r.json()
        check("5 generation history returns twelve months",
              [r.status_code, len(g["months"]), g["read_only"]], [200, 12, True])

        r = await cli.get("/api/admin/paid-leave/employee-history", headers=H,
                          params={"employee_id": emp["id"], "year": 2026})
        h = r.json()
        check("6 admin employee history responds read-only",
              [r.status_code, h["read_only"], h["employee"]["employee_id"]], [200, True, emp["id"]])
        r = await cli.get("/api/admin/paid-leave/employee-history", headers=H,
                          params={"employee_id": emp["id"], "year": 2026, "month": 11})
        check("7 the month filter is accepted", r.status_code, 200)

        r = await cli.get("/api/employee/paid-leave/history", headers=E, params={"year": 2026})
        me = r.json()
        check("8 the employee sees their own history inline", r.status_code, 200)
        check("9 it is scoped to the signed-in employee",
              me["employee"]["emp_name"], emp["full_name"])
        r = await cli.get("/api/employee/paid-leave/history", headers=E,
                          params={"year": 2026, "employee_id": other["id"]})
        check("10 an employee_id in the request cannot widen the scope",
              r.json()["employee"]["emp_name"], emp["full_name"])
        r = await cli.get("/api/admin/paid-leave/employee-history", headers=E,
                          params={"employee_id": other["id"], "year": 2026})
        check("11 an employee cannot call the admin history endpoint", r.status_code, 403)
        r = await cli.get("/api/admin/paid-leave/balances", headers=E, params={"status": "active"})
        check("12 an employee cannot call the admin balances endpoint", r.status_code, 403)
        r = await cli.get("/api/admin/paid-leave/generation-history", params={"year": 2026})
        check("13 the endpoints require authentication", r.status_code in (401, 403), True)

    after = {c: await db[c].count_documents({}) for c in colls}
    check("14 none of those reads wrote a single record", after, before)
    print(f"\n{'ALL PASS' if not FAILED else 'FAILURES'} ({PASSED} checks)"
          + (f" — {FAILED}" if FAILED else ""))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
