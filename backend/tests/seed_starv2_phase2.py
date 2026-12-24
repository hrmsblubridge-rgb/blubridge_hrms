"""Phase 2 additions to the ISOLATED Star Reward V2 test data (dummy only).

Run AFTER seed_starv2_test.py. Adds:
  * an employee login linked to SR001 (module-visibility tests)
  * SR005 with one verified No Show (-3) in four consecutive V2 months
    (Unsafe Flag escalation thresholds)
  * attendance punches and leaves for SR002 so the V2 leave findings have data
"""
import asyncio
import hashlib
import os
import uuid
from datetime import datetime, timezone

import motor.motor_asyncio as motor
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
assert os.environ['DB_NAME'].endswith('_test')

sha = lambda p: hashlib.sha256(p.encode()).hexdigest()           # noqa: E731
now = lambda: datetime.now(timezone.utc).isoformat()             # noqa: E731
MONTHS = ["2026-10", "2026-11", "2026-12", "2027-01"]
CRITERIA = [
    ("P01", "Full Attendance", 1, "automated", "monthly", 2),
    ("P02", "Performance", 1, "manual", "weekly", 5),
    ("P03", "Innovation", 1, "manual", "monthly", 3),
    ("P04", "Learning", 1, "manual", "weekly", 5),
    ("P05", "Research Hours Attendance", 1, "automated", "weekly", 5),
    ("P06", "Extra Effort", 1, "automated", "instance", None),
    ("N01", "Invalid Leave Request", -1, "automated", "instance", None),
    ("N02", "Emergency Leave Violation", -1, "automated", "instance", None),
    ("N03", "Frequent Emergencies", -1, "automated", "monthly", 3),
    ("N04", "Short Research Duration", -1, "automated", "weekly", None),
    ("N05", "No Proof / Verification", -1, "automated", "instance", None),
    ("N06", "Frequent Absences", -1, "automated", "monthly", 3),
    ("N07", "No Show / Unreachable", -1, "manual", "instance", None),
    ("N08", "Unsafe Conduct", -1, "manual", "instance", None),
    ("N09", "Monthly Late Arrivals (More than 3)", -1, "automated", "monthly", 1),
    ("P07", "Ownership", 1, "manual", "monthly", 4),
]


async def main():
    db = motor.AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    for c in ("brsf_v2_awards", "brsf_v2_alerts", "brsf_v2_noshow", "brsf_v2_results",
              "brsf_v2_month_status", "brsf_v2_preview", "brsf_v2_audit"):
        await db[c].delete_many({})
    await db.employees.delete_many({"team": "Phase2"})

    sr001 = await db.employees.find_one({"custom_employee_id": "SR001"}, {"_id": 0, "id": 1})
    await db.users.delete_many({"username": "sr001"})
    await db.users.insert_one({
        "id": str(uuid.uuid4()), "username": "sr001", "email": "sr001@example.com",
        "password_hash": sha("Employee@2109"), "name": "Perfect Eleven", "role": "employee",
        "employee_id": sr001["id"], "is_active": True, "is_first_login": False,
        "created_at": now()})

    # policy acknowledgements for the dummy employee (policy enforcement is on
    # in preview; this keeps the V2 visibility test focused on module visibility)
    await db.policy_ack_records.delete_many({"employee_id": sr001["id"]})
    async for pol in db.policies.find({}, {"_id": 0, "id": 1, "current_version_id": 1, "version": 1}):
        await db.policy_ack_records.insert_one({
            "id": str(uuid.uuid4()), "policy_id": pol["id"], "employee_id": sr001["id"],
            "policy_version_id": pol.get("current_version_id"),
            "policy_version": pol.get("version"), "acknowledged_at": now(), "source": "seed"})

    # SR005 — one verified No Show per month across four V2 months
    eid = str(uuid.uuid4())
    await db.employees.insert_one({
        "id": eid, "emp_id": "SR005", "custom_employee_id": "SR005", "full_name": "Flag History",
        "official_email": "sr005@example.com", "department": "Research Unit", "team": "Gamma",
        "designation": "Research Associate", "employment_type": "Full-Time",
        "employee_status": "Active", "date_of_joining": "2025-01-01",
        "confirmation_date": "2025-07-01", "is_deleted": False,
        "created_at": now(), "updated_at": now()})
    await db.brsf_employee_salaries.insert_one({
        "id": str(uuid.uuid4()), "employee_id": eid, "effective_month": "2026-10",
        "gross_salary": 50000, "employee_name": "Flag History", "created_at": now(),
        "updated_at": now(), "created_by": "seed", "history": []})

    for month in MONTHS:
        year, mon = int(month[:4]), int(month[5:7])
        docs = []
        for code, name, sign, ctype, freq, cap in CRITERIA:
            doc = {"id": str(uuid.uuid4()), "employee_id": eid, "year": year, "month": mon,
                   "code": code, "name": name, "sign": sign, "type": ctype, "frequency": freq,
                   "cap": cap, "system_value": 0 if ctype == "automated" else None,
                   "system_children": [], "system_note": None, "entry_mode": "monthly",
                   "manual_value": 0, "weekly": [], "instances": [], "child_overrides": {},
                   "override_value": None, "final_value": 0,
                   "created_at": now(), "updated_at": now()}
            if code == "N07":
                doc["instances"] = [{"id": str(uuid.uuid4()), "date": f"{month}-05", "value": -3,
                                     "note": "Seeded verified No Show", "added_by": "seed",
                                     "added_at": now()}]
                doc["final_value"] = -3
            if code == "P01":
                doc["system_value"] = 2
                doc["final_value"] = 2
            docs.append(doc)
        await db.brsf_star_lines.insert_many(docs)
    print("phase2 seeded; SR005 =", eid, "employee login = sr001 / Employee@2109")


asyncio.run(main())
