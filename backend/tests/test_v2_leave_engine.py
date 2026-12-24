"""Star Reward V2 Phase 2 — leave timing / validity / proof / late / No Show engine tests.

Seeds its OWN dummy employees in the ISOLATED test database and asserts the V2
findings. Nothing here touches production data.
"""
import asyncio
import os
import sys
import uuid
from datetime import date, datetime

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
assert os.environ['DB_NAME'].endswith('_test'), 'refusing to run outside an isolated test DB'
sys.path.insert(0, '/app/backend')

import motor.motor_asyncio as motor        # noqa: E402
import server                               # noqa: E402
import brsf_stars                           # noqa: E402
import brsf_v2_leave as v2leave             # noqa: E402
from brsf_stars import compute_monthly_late_n09  # noqa: E402

db = None


def _bind_loop():
    """Rebind the Motor client to this script's event loop."""
    global db
    db = motor.AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    server.db = db
    brsf_stars.db = db
    v2leave.db = db

MONTH = "2026-11"
FAILED = []


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {got!r} expected {want!r}")
    if not ok:
        FAILED.append(name)


async def employee(code, name):
    eid = str(uuid.uuid4())
    await db.employees.insert_one({
        "id": eid, "emp_id": code, "custom_employee_id": code, "full_name": name,
        "department": "Research Unit", "team": "Phase2", "designation": "Research Associate",
        "employment_type": "Full-Time", "employee_status": "Active",
        "date_of_joining": "2025-01-01", "confirmation_date": "2025-07-01",
        "is_deleted": False, "created_at": datetime.now().isoformat()})
    return eid


async def leave(eid, ltype, split, start, end=None, applied=None, doc=None, reason="",
                validity=None, status="approved"):
    await db.leaves.insert_one({
        "id": str(uuid.uuid4()), "employee_id": eid, "leave_type": ltype, "leave_split": split,
        "start_date": start, "end_date": end or start, "created_at": applied,
        "supporting_document_url": doc, "reason": reason, "leave_validity": validity,
        "status": status})


async def punch(eid, iso, time24):
    d = datetime.strptime(iso, "%Y-%m-%d")
    await db.attendance.insert_one({
        "id": str(uuid.uuid4()), "employee_id": eid, "date": d.strftime("%d-%m-%Y"),
        "check_in_24h": time24, "check_in": time24, "status": "Present"})


async def late_request(eid, iso, applied, status="pending"):
    await db.late_requests.insert_one({
        "id": str(uuid.uuid4()), "employee_id": eid, "date": iso,
        "created_at": applied, "status": status})


async def findings(eid):
    emp = await db.employees.find_one({"id": eid}, {"_id": 0})
    return await v2leave.leave_findings(emp, MONTH)


def total(rows):
    return sum(r["value"] for r in rows)


async def main():
    _bind_loop()
    for c in ("employees", "leaves", "attendance", "late_requests"):
        await db[c].delete_many({"team": "Phase2"} if c == "employees" else {})
    await db.employees.delete_many({"team": "Phase2"})

    # 9. Full Day Sick before / after 09:00 (and the 09:00 boundary)
    e = await employee("P201", "Sick Late")
    await leave(e, "Sick Leave", "Full Day", "2026-11-10", applied="2026-11-10T09:15:00",
                reason="Fever")
    f = await findings(e)
    check("T09a full-day sick applied 09:15 → -1", total(f["n01"]), -1)

    e = await employee("P202", "Sick Timely")
    await leave(e, "Sick Leave", "Full Day", "2026-11-10", applied="2026-11-10T08:45:00",
                reason="Fever")
    f = await findings(e)
    check("T09b full-day sick applied 08:45 → 0", total(f["n01"]), 0)

    e = await employee("P203", "Sick Exact Nine")
    await leave(e, "Sick Leave", "Full Day", "2026-11-10", applied="2026-11-10T09:00:00",
                reason="Fever")
    f = await findings(e)
    check("T09c 09:00 sharp is not before 09:00 → -1", total(f["n01"]), -1)

    # 10. First Half Emergency before / after the cutoff (+ missing proof)
    e = await employee("P204", "First Half Emergency Late")
    await leave(e, "Emergency Leave", "First Half", "2026-11-10", applied="2026-11-10T09:30:00")
    f = await findings(e)
    check("T10a first-half emergency 09:30 timing → -1", total(f["n01"]), -1)
    check("T10b same case missing proof → -2", total(f["n02"]), -2)
    check("T10c combined -1 + -2", total(f["n01"]) + total(f["n02"]), -3)
    check("T16 no duplicate -3 proof penalty", total(f["n05"]), 0)

    e = await employee("P205", "First Half Emergency Timely")
    await leave(e, "Emergency Leave", "First Half", "2026-11-10", applied="2026-11-10T08:10:00",
                reason="Family emergency")
    f = await findings(e)
    check("T10d first-half emergency 08:10 with reason → 0",
          total(f["n01"]) + total(f["n02"]), 0)

    # 11/12. Second Half after a valid first-half login
    e = await employee("P206", "Second Half Sick Exempt")
    await punch(e, "2026-11-10", "10:15")
    await leave(e, "Sick Leave", "Second Half", "2026-11-10", applied="2026-11-10T12:30:00",
                reason="Unwell")
    f = await findings(e)
    check("T11 second-half sick after 10:15 login → 0", total(f["n01"]), 0)
    check("T11b exemption recorded", bool(f["n01"][0]["exemption"]), True)

    e = await employee("P207", "Second Half Emergency Exempt")
    await punch(e, "2026-11-10", "10:20")
    await leave(e, "Emergency Leave", "Second Half", "2026-11-10", applied="2026-11-10T13:30:00",
                reason="Family emergency")
    f = await findings(e)
    check("T12 second-half emergency after 10:20 login → 0", total(f["n01"]), 0)

    # 13. Second Half without a qualifying punch
    e = await employee("P208", "Second Half No Punch")
    await leave(e, "Sick Leave", "Second Half", "2026-11-10", applied="2026-11-10T13:30:00",
                reason="Unwell")
    f = await findings(e)
    check("T13 second half without first-half punch → -1", total(f["n01"]), -1)

    # 8. Leave Validity integration
    e = await employee("P209", "Validity Valid")
    await leave(e, "Sick Leave", "Full Day", "2026-11-10", applied="2026-11-10T10:00:00",
                reason="Unwell", validity="Valid Leave")
    f = await findings(e)
    check("T08a late application verified Valid Leave → 0", total(f["n01"]), 0)

    e = await employee("P210", "Validity Invalid Once")
    await leave(e, "Sick Leave", "Full Day", "2026-11-10", applied="2026-11-10T10:00:00",
                reason="Unwell", validity="Invalid Leave")
    f = await findings(e)
    check("T08b timing breach + Invalid Leave counted once → -1", total(f["n01"]), -1)

    e = await employee("P211", "Validity Invalid Only")
    await leave(e, "Casual Leave", "Full Day", "2026-11-12", applied="2026-11-01T10:00:00",
                reason="Personal", validity="Invalid Leave")
    f = await findings(e)
    check("T08c verified invalid without a timing rule → -1", total(f["n01"]), -1)

    e = await employee("P212", "Validity Not Set")
    await leave(e, "Sick Leave", "Full Day", "2026-11-10", applied="2026-11-10T10:00:00",
                reason="Unwell")
    f = await findings(e)
    check("T08d late application, validity not set → -1", total(f["n01"]), -1)
    check("T08e review raised for unset validity", any("Validity not set" in r for r in f["review"]), True)

    # 14. Doctor's certificate
    e = await employee("P213", "Sick Three Days")
    await leave(e, "Sick Leave", "Full Day", "2026-11-09", end="2026-11-11",
                applied="2026-11-09T08:00:00", reason="Flu")
    f = await findings(e)
    check("T14a sick 3 days without a certificate → -3", total(f["n05"]), -3)
    check("T14b timely application keeps N01 at 0", total(f["n01"]), 0)

    e = await employee("P214", "Sick Two Days")
    await leave(e, "Sick Leave", "Full Day", "2026-11-09", end="2026-11-10",
                applied="2026-11-09T08:00:00", reason="Flu")
    f = await findings(e)
    check("T14c sick 2 days needs no certificate → 0", total(f["n05"]), 0)

    e = await employee("P215", "Sick Three Days With Note")
    await leave(e, "Sick Leave", "Full Day", "2026-11-09", end="2026-11-11",
                applied="2026-11-09T08:00:00", reason="Flu", doc="https://files/doc.pdf")
    f = await findings(e)
    check("T14d sick 3 days with certificate → 0", total(f["n05"]), 0)

    # 15. Missing emergency proof only
    e = await employee("P216", "Emergency No Proof")
    await leave(e, "Emergency Leave", "Full Day", "2026-11-10", applied="2026-11-10T08:00:00")
    f = await findings(e)
    check("T15a timely emergency without proof → -2", total(f["n02"]), -2)
    check("T15b no timing deduction for a timely emergency", total(f["n01"]), 0)

    # planned leave notice
    e = await employee("P217", "Planned Short Notice")
    await leave(e, "Pre-Planned Leave", "Full Day", "2026-11-12", applied="2026-11-10T10:00:00",
                reason="Travel")
    f = await findings(e)
    check("T09d planned leave 2 days in advance → -1", total(f["n01"]), -1)

    e = await employee("P218", "Planned Proper Notice")
    await leave(e, "Pre-Planned Leave", "Full Day", "2026-11-16", applied="2026-11-10T10:00:00",
                reason="Travel")
    f = await findings(e)
    check("T09e planned leave 6 days in advance → 0", total(f["n01"]), 0)

    # 17-22. Late entry automation (existing V1 N09 engine, V2 reporting time 10:30)
    e = await employee("P219", "Four Late Days")
    for d in ("2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"):
        await punch(e, d, "10:45")
    r = await compute_monthly_late_n09(e, date(2026, 11, 1), date(2026, 11, 30))
    check("T18a four late arrivals counted", sum(1 for c in r["children"] if c["counted"]), 4)
    check("T18b fourth late entry → -1", r["value"], -1)

    e = await employee("P220", "Timely Late Request")
    await punch(e, "2026-11-03", "10:45")
    await late_request(e, "2026-11-03", "2026-11-03T09:10:00", status="pending")
    r = await compute_monthly_late_n09(e, date(2026, 11, 1), date(2026, 11, 30))
    check("T19 pending request before 09:30 exempts the date",
          sum(1 for c in r["children"] if c["counted"]), 0)

    e = await employee("P221", "Approved Late Request After Cutoff")
    await punch(e, "2026-11-03", "10:45")
    await late_request(e, "2026-11-03", "2026-11-03T09:45:00", status="approved")
    r = await compute_monthly_late_n09(e, date(2026, 11, 1), date(2026, 11, 30))
    check("T20 approved request after 09:30 still counts",
          sum(1 for c in r["children"] if c["counted"]), 1)

    e = await employee("P222", "Rejected Late Request")
    await punch(e, "2026-11-03", "10:45")
    await late_request(e, "2026-11-03", "2026-11-03T09:10:00", status="rejected")
    r = await compute_monthly_late_n09(e, date(2026, 11, 1), date(2026, 11, 30))
    check("T21 rejected request gives no exemption",
          sum(1 for c in r["children"] if c["counted"]), 1)

    e = await employee("P223", "First Half Leave Late Punch")
    await punch(e, "2026-11-03", "14:30")
    await leave(e, "Sick Leave", "First Half", "2026-11-03", applied="2026-11-03T08:00:00",
                reason="Unwell")
    r = await compute_monthly_late_n09(e, date(2026, 11, 1), date(2026, 11, 30))
    check("T22 first-half leave excludes the late punch",
          sum(1 for c in r["children"] if c["counted"]), 0)

    e = await employee("P224", "On Time")
    await punch(e, "2026-11-03", "10:30")
    r = await compute_monthly_late_n09(e, date(2026, 11, 1), date(2026, 11, 30))
    check("T07b punch exactly at 10:30 is not late", len(r["children"]), 0)

    print("\n" + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
