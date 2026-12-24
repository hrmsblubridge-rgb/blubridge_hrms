"""Seed an ISOLATED DB for Star Reward V2 API tests (dummy data only)."""
import asyncio, hashlib, os, uuid
from datetime import datetime, timezone
import motor.motor_asyncio as m
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
db = m.AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
assert os.environ['DB_NAME'].endswith('_test')

sha = lambda p: hashlib.sha256(p.encode()).hexdigest()
now = lambda: datetime.now(timezone.utc).isoformat()
MONTH = "2026-11"          # W = 5
YEAR, MON = 2026, 11
WEEKS = [("2026-11-02", "2026-11-07"), ("2026-11-09", "2026-11-14"), ("2026-11-16", "2026-11-21"),
         ("2026-11-23", "2026-11-28"), ("2026-11-30", "2026-11-30")]


def line(emp, code, name, sign, ctype, freq, cap, **kw):
    doc = {"id": str(uuid.uuid4()), "employee_id": emp, "year": YEAR, "month": MON, "code": code,
           "name": name, "sign": sign, "type": ctype, "frequency": freq, "cap": cap,
           "system_value": None, "system_children": [], "system_note": None,
           "entry_mode": "monthly", "manual_value": 0, "weekly": [], "instances": [],
           "child_overrides": {}, "override_value": None, "final_value": 0,
           "created_at": now(), "updated_at": now()}
    doc.update(kw)
    return doc


def research_children(avgs):
    out = []
    for i, (avg, (s, e)) in enumerate(zip(avgs, WEEKS), start=1):
        out.append({"week": i, "start": s, "end": e, "key": f"week:{s}",
                    "value": 1 if (avg or 0) >= 600 else 0,
                    "eligible_days": 0 if avg is None else 6,
                    "avg_minutes": avg, "avg_hhmm": None, "total_minutes": 0})
    return out


async def main():
    for c in ("users", "employees", "brsf_star_lines", "brsf_employee_salaries",
              "brsf_month_locks", "brsf_salary_import_batches", "brsf_star_audit"):
        await db[c].delete_many({})
    await db.users.insert_one({"id": str(uuid.uuid4()), "username": "admin", "email": "admin@test.local",
                               "password_hash": sha("HrAdmin@2109"), "name": "HR Admin", "role": "hr",
                               "is_active": True, "is_first_login": False, "created_at": now()})

    people = [
        # code, name, team, weekly research averages, extra dates, gross, salary month
        ("SR001", "Perfect Eleven", "Alpha", [660] * 5, 2, 55000, "2026-10"),
        ("SR002", "Ten Thirty", "Alpha", [630] * 5, 2, 45000, "2026-10"),
        ("SR003", "Pending Salary", "Beta", [660] * 5, 2, None, None),
        ("SR004", "Mixed Weeks", "Beta", [660, 630, 600, 540, None], 7, 66000, "2026-10"),
    ]
    ids = {}
    for code, name, team, avgs, extra, gross, eff in people:
        eid = str(uuid.uuid4())
        ids[code] = eid
        await db.employees.insert_one({
            "id": eid, "emp_id": code, "custom_employee_id": code, "full_name": name,
            "official_email": f"{code.lower()}@example.com", "department": "Research Unit",
            "team": team, "designation": "Research Associate", "employment_type": "Full-Time",
            "employee_status": "Active", "date_of_joining": "2025-01-01",
            "confirmation_date": "2025-07-01", "office_location": "Chennai",
            "is_deleted": False, "created_at": now(), "updated_at": now()})
        if gross is not None:
            await db.brsf_employee_salaries.insert_one({
                "id": str(uuid.uuid4()), "employee_id": eid, "effective_month": eff,
                "gross_salary": gross, "employee_name": name, "created_at": now(),
                "updated_at": now(), "created_by": "seed", "history": []})

        weekly_learning = [{"week": i, "start": s, "end": e, "value": 1} for i, (s, e) in enumerate(WEEKS, 1)]
        extra_children = [{"date": f"2026-11-{d:02d}", "kind": "Sunday", "key": f"date:2026-11-{d:02d}",
                           "work": "Full Day", "value": 1} for d in (1, 8, 15, 22, 29, 7, 14)[:extra]]
        docs = [
            line(eid, "P01", "Full Attendance", 1, "automated", "monthly", 2,
                 system_value=2, final_value=2),
            line(eid, "P04", "Learning", 1, "manual", "weekly", 5,
                 entry_mode="weekly", weekly=weekly_learning, final_value=5),
            line(eid, "P02", "Performance", 1, "manual", "weekly", 5,
                 entry_mode="weekly", weekly=weekly_learning, final_value=5),
            line(eid, "P03", "Innovation", 1, "manual", "monthly", 3,
                 manual_value=3, final_value=3),
            line(eid, "P07", "Ownership", 1, "manual", "monthly", 4,
                 manual_value=4, final_value=4),
            line(eid, "P05", "Research Hours Attendance", 1, "automated", "weekly", 5,
                 system_children=research_children(avgs), system_value=0, final_value=0),
            line(eid, "P06", "Extra Effort", 1, "automated", "instance", None,
                 system_children=extra_children, system_value=len(extra_children),
                 final_value=len(extra_children)),
        ]
        for code_, name_, sign_, cap_ in [("N01", "Invalid Leave Request", -1, None),
                                          ("N02", "Emergency Leave Violation", -1, None),
                                          ("N03", "Frequent Emergencies", -1, 3),
                                          ("N04", "Short Research Duration", -1, None),
                                          ("N05", "No Proof / Verification", -1, None),
                                          ("N06", "Frequent Absences", -1, 3),
                                          ("N07", "No Show / Unreachable", -1, None),
                                          ("N08", "Unsafe Conduct", -1, None),
                                          ("N09", "Monthly Late Arrivals (More than 3)", -1, 1)]:
            docs.append(line(eid, code_, name_, sign_,
                             "manual" if code_ in ("N07", "N08") else "automated",
                             "instance" if code_ in ("N01", "N02", "N04", "N05", "N07", "N08") else "monthly",
                             cap_, system_value=0, final_value=0))
        await db.brsf_star_lines.insert_many(docs)
    print("seeded", MONTH, ids)

asyncio.run(main())
