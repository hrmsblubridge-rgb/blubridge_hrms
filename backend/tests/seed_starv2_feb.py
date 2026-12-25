"""February-2027 (W=4) financial scenarios + an eligible employee with no star
lines. ISOLATED test data only."""
import asyncio
import os
import uuid
from datetime import datetime, timezone

import motor.motor_asyncio as motor
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
assert os.environ['DB_NAME'].endswith('_test')

now = lambda: datetime.now(timezone.utc).isoformat()      # noqa: E731
YEAR, MON = 2027, 2
WEEKS = [("2027-02-01", "2027-02-06"), ("2027-02-08", "2027-02-13"),
         ("2027-02-15", "2027-02-20"), ("2027-02-22", "2027-02-27")]
EXTRA_DATES = ["2027-02-07", "2027-02-14", "2027-02-21"]


def line(emp, code, name, sign, ctype, freq, cap, **kw):
    doc = {"id": str(uuid.uuid4()), "employee_id": emp, "year": YEAR, "month": MON, "code": code,
           "name": name, "sign": sign, "type": ctype, "frequency": freq, "cap": cap,
           "system_value": None, "system_children": [], "system_note": None,
           "entry_mode": "monthly", "manual_value": 0, "weekly": [], "instances": [],
           "child_overrides": {}, "override_value": None, "final_value": 0,
           "created_at": now(), "updated_at": now()}
    doc.update(kw)
    return doc


async def main():
    db = motor.AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    await db.brsf_star_lines.delete_many({"year": YEAR, "month": MON})
    await db.employees.delete_many({"custom_employee_id": {"$in": ["FEB0", "FEB1", "FEB2", "NOLINE"]}})
    await db.brsf_employee_salaries.delete_many({"employee_name": {"$in": ["Feb Zero Extra",
                                                                          "Feb One Extra",
                                                                          "Feb Two Extra",
                                                                          "No Lines Employee"]}})

    async def employee(code, name, team="February"):
        eid = str(uuid.uuid4())
        await db.employees.insert_one({
            "id": eid, "emp_id": code, "custom_employee_id": code, "full_name": name,
            "official_email": f"{code.lower()}@example.com", "department": "Research Unit",
            "team": team, "designation": "Research Associate", "employment_type": "Full-Time",
            "employee_status": "Active", "date_of_joining": "2025-01-01",
            "confirmation_date": "2025-07-01", "is_deleted": False,
            "created_at": now(), "updated_at": now()})
        return eid

    for code, name, extra in (("FEB0", "Feb Zero Extra", 0), ("FEB1", "Feb One Extra", 1),
                              ("FEB2", "Feb Two Extra", 2)):
        eid = await employee(code, name)
        await db.brsf_employee_salaries.insert_one({
            "id": str(uuid.uuid4()), "employee_id": eid, "effective_month": "2027-01",
            "gross_salary": 66000, "employee_name": name, "created_at": now(),
            "updated_at": now(), "created_by": "seed", "history": []})
        weekly = [{"week": i, "start": s, "end": e, "value": 1}
                  for i, (s, e) in enumerate(WEEKS, 1)]
        research = [{"week": i, "start": s, "end": e, "key": f"week:{s}", "value": 1,
                     "eligible_days": 6, "avg_minutes": 660, "avg_hhmm": "11:00",
                     "total_minutes": 3960}
                    for i, (s, e) in enumerate(WEEKS, 1)]
        extras = [{"date": d, "kind": "Sunday", "key": f"date:{d}", "work": "Full Day",
                   "value": 1} for d in EXTRA_DATES[:extra]]
        docs = [
            line(eid, "P01", "Full Attendance", 1, "automated", "monthly", 2,
                 system_value=2, final_value=2),
            line(eid, "P04", "Learning", 1, "manual", "weekly", 5,
                 entry_mode="weekly", weekly=weekly, final_value=len(weekly)),
            line(eid, "P02", "Performance", 1, "manual", "weekly", 5,
                 entry_mode="weekly", weekly=weekly, final_value=len(weekly)),
            line(eid, "P03", "Innovation", 10, "manual", "monthly", 10, manual_value=10, final_value=10),
            line(eid, "P07", "Ownership", 1, "manual", "monthly", 4, manual_value=4, final_value=4),
            line(eid, "P05", "Research Hours Attendance", 1, "automated", "weekly", 5,
                 system_children=research, system_value=4, final_value=4),
            line(eid, "P06", "Extra Effort", 1, "automated", "instance", None,
                 system_children=extras, system_value=len(extras), final_value=len(extras)),
        ]
        for c, n, cap in [("N01", "Invalid Leave Request", None),
                          ("N02", "Emergency Leave Violation", None),
                          ("N03", "Frequent Emergencies", 3),
                          ("N04", "Short Research Duration", None),
                          ("N05", "No Proof / Verification", None),
                          ("N06", "Frequent Absences", 3),
                          ("N07", "No Show / Unreachable", None),
                          ("N08", "Unsafe Conduct", None),
                          ("N09", "Monthly Late Arrivals (More than 3)", 1)]:
            docs.append(line(eid, c, n, -1, "manual" if c in ("N07", "N08") else "automated",
                             "instance" if c in ("N01", "N02", "N04", "N05", "N07", "N08") else "monthly",
                             cap, system_value=0, final_value=0))
        await db.brsf_star_lines.insert_many(docs)

    # eligible employee with NO star lines at all, and no salary configured
    await employee("NOLINE", "No Lines Employee", team="Alpha")
    print("february + no-line employees seeded")


asyncio.run(main())
