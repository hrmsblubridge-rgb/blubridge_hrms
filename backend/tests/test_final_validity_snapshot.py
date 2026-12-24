"""FINAL ACCEPTANCE — Leave Validity correction and finalized-snapshot protection
against source-data changes. Isolated dummy data only."""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
assert os.environ['DB_NAME'].endswith('_test'), 'refusing to run outside an isolated test DB'
sys.path.insert(0, '/app/backend')

import motor.motor_asyncio as motor        # noqa: E402
import server                              # noqa: E402
import brsf_stars                          # noqa: E402
import brsf_salary                         # noqa: E402
import brsf_v2_leave as v2leave            # noqa: E402
import brsf_v2_api as v2api                # noqa: E402

MONTH = "2026-11"
FAILED = []
now = lambda: datetime.now(timezone.utc).isoformat()      # noqa: E731


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {got!r} expected {want!r}")
    if not ok:
        FAILED.append(name)


def bind(db):
    for mod in (server, brsf_stars, brsf_salary, v2leave, v2api):
        mod.db = db


async def main():
    db = motor.AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    bind(db)
    await db.employees.delete_many({"team": "Acceptance"})
    await db.leaves.delete_many({"reason": "acceptance-validity"})

    eid = str(uuid.uuid4())
    await db.employees.insert_one({
        "id": eid, "emp_id": "ACC1", "custom_employee_id": "ACC1", "full_name": "Validity Case",
        "department": "Research Unit", "team": "Acceptance", "designation": "Research Associate",
        "employment_type": "Full-Time", "employee_status": "Active",
        "date_of_joining": "2025-01-01", "confirmation_date": "2025-07-01",
        "is_deleted": False, "created_at": now()})
    emp = await db.employees.find_one({"id": eid}, {"_id": 0})
    leave_id = str(uuid.uuid4())
    await db.leaves.insert_one({
        "id": leave_id, "employee_id": eid, "leave_type": "Sick Leave", "leave_split": "Full Day",
        "start_date": "2026-11-10", "end_date": "2026-11-10",
        "created_at": "2026-11-10T09:40:00", "reason": "acceptance-validity",
        "supporting_document_url": None, "leave_validity": None, "status": "approved"})

    print("== 6. Leave Validity states ==")
    f = await v2leave.leave_findings(emp, MONTH)
    check("6a pending validity + late submission → -1 with a review note",
          (sum(r["value"] for r in f["n01"]), bool(f["review"])), (-1, True))

    await db.leaves.update_one({"id": leave_id}, {"$set": {"leave_validity": "Valid Leave"}})
    emp = await db.employees.find_one({"id": eid}, {"_id": 0})
    f = await v2leave.leave_findings(emp, MONTH)
    check("6b corrected to Valid Leave → deduction removed", sum(r["value"] for r in f["n01"]), 0)

    await db.leaves.update_one({"id": leave_id}, {"$set": {"leave_validity": "Invalid Leave"}})
    f = await v2leave.leave_findings(emp, MONTH)
    check("6c corrected to Invalid Leave → counted once, not twice",
          (sum(r["value"] for r in f["n01"]), len(f["n01"])), (-1, 1))

    await db.leaves.update_one({"id": leave_id},
                               {"$set": {"status": "rejected", "leave_validity": "Invalid Leave"}})
    f = await v2leave.leave_findings(emp, MONTH)
    check("6d a rejected request is not evaluated as an approved leave", len(f["n01"]), 0)
    await db.leaves.update_one({"id": leave_id},
                               {"$set": {"status": "approved", "leave_validity": "Invalid Leave"}})

    # the applied V2 deduction follows the corrected validity, overrides survive
    await brsf_stars.sync_lines(emp, MONTH)
    before = await v2api.compute_v2(emp, MONTH, use_snapshot=False)
    n01_before = next(d["value"] for d in before["deductions"] if d["code"] == "N01")
    await db.leaves.update_one({"id": leave_id}, {"$set": {"leave_validity": "Valid Leave"}})
    after = await v2api.compute_v2(emp, MONTH, use_snapshot=False)
    n01_after = next(d["value"] for d in after["deductions"] if d["code"] == "N01")
    check("6e an untouched automated deduction recalculates after a validity correction",
          (n01_before, n01_after), (-1, 0))

    await db.leaves.update_one({"id": leave_id}, {"$set": {"leave_validity": "Invalid Leave"}})
    line = await db.brsf_star_lines.find_one({"employee_id": eid, "year": 2026, "month": 11,
                                              "code": "N01"}, {"_id": 0})
    await db.brsf_star_lines.update_one(
        {"id": line["id"]},
        {"$set": {"child_overrides": {f"leave:{leave_id}": {"value": 0, "note": "HR waived",
                                                            "by": "test", "at": now()}}}})
    waived = await v2api.compute_v2(emp, MONTH, use_snapshot=False)
    check("6f an Admin waiver survives a later validity change",
          next(d["value"] for d in waived["deductions"] if d["code"] == "N01"), 0)

    print("\n== 8. Finalized snapshot protection ==")
    await db.brsf_employee_salaries.delete_many({"employee_id": eid})
    await db.brsf_employee_salaries.insert_one({
        "id": str(uuid.uuid4()), "employee_id": eid, "effective_month": "2026-10",
        "gross_salary": 55000, "employee_name": "Validity Case", "created_at": now(),
        "updated_at": now(), "created_by": "test", "history": []})
    # a verified weekly achievement so the snapshot carries real values
    p04 = await db.brsf_star_lines.find_one({"employee_id": eid, "year": 2026, "month": 11,
                                             "code": "P04"}, {"_id": 0})
    await db.brsf_star_lines.update_one(
        {"id": p04["id"]},
        {"$set": {"entry_mode": "weekly", "final_value": 2,
                  "weekly": [{"week": 1, "start": "2026-11-02", "end": "2026-11-07", "value": 1},
                             {"week": 2, "start": "2026-11-09", "end": "2026-11-14", "value": 1}]}})
    snapshot = await v2api.snapshot_month(MONTH, {"full_name": "acceptance", "id": "test"})
    stored = await db.brsf_v2_results.find_one({"employee_id": eid, "month": MONTH}, {"_id": 0})
    frozen = stored["result"]
    check("8a snapshot stored for the finalized month", bool(frozen) and stored["finalized"], True)
    keys = ("W", "attendance_star", "learning_weeks", "performance_weeks", "innovation",
            "ownership", "R", "extra_days", "score", "rating", "level", "deduction_total",
            "unsafe_flags")
    check("8b snapshot carries the full result",
          all(k in frozen for k in keys)
          and all(k in frozen["money"] for k in ("eligible_gross", "cap", "reward_amount",
                                                 "learning_share", "attendance_share",
                                                 "salary_effective_month"))
          and all(k in frozen["breakdown"] for k in ("payable_learning", "payable_performance",
                                                     "payable_research", "N")), True)

    # change every source after finalization
    await db.brsf_employee_salaries.update_one({"employee_id": eid},
                                               {"$set": {"gross_salary": 95000}})
    await db.attendance.insert_one({"id": str(uuid.uuid4()), "employee_id": eid,
                                    "date": "20-11-2026", "check_in_24h": "11:45",
                                    "check_in": "11:45", "status": "Present"})
    await db.leaves.update_one({"id": leave_id}, {"$set": {"leave_validity": "Valid Leave"}})
    await db.brsf_star_lines.update_one(
        {"employee_id": eid, "year": 2026, "month": 11, "code": "P05"},
        {"$set": {"system_children": [{"week": 1, "start": "2026-11-02", "end": "2026-11-07",
                                       "key": "week:2026-11-02", "value": 3, "eligible_days": 6,
                                       "avg_minutes": 660, "avg_hhmm": "11:00"}],
                  "system_value": 3, "final_value": 3}})
    await db.brsf_star_lines.update_one(
        {"employee_id": eid, "year": 2026, "month": 11, "code": "P04"},
        {"$set": {"weekly": [{"week": 1, "start": "2026-11-02", "end": "2026-11-07", "value": 1},
                             {"week": 2, "start": "2026-11-09", "end": "2026-11-14", "value": 1},
                             {"week": 3, "start": "2026-11-16", "end": "2026-11-21", "value": 1},
                             {"week": 4, "start": "2026-11-23", "end": "2026-11-28", "value": 1}],
                  "final_value": 4}})
    await db.employees.update_one({"id": eid}, {"$set": {"team": "Acceptance-Moved"}})

    emp2 = await db.employees.find_one({"id": eid}, {"_id": 0})
    served = await v2api.compute_v2(emp2, MONTH)
    for field in ("score", "rating", "level", "learning_weeks", "R", "attendance_star",
                  "deduction_total", "W"):
        check(f"8c finalized {field} is unchanged after the source change",
              served[field], frozen[field])
    check("8d finalized salary snapshot and reward are unchanged",
          (served["money"]["eligible_gross"], served["money"]["cap"],
           served["money"]["reward_amount"], served["money"]["learning_share"]),
          (frozen["money"]["eligible_gross"], frozen["money"]["cap"],
           frozen["money"]["reward_amount"], frozen["money"]["learning_share"]))
    check("8e finalized recognition and team contribution are unchanged",
          served["recognition"], frozen["recognition"])
    check("8f the served result is flagged as the stored snapshot",
          served.get("from_snapshot"), True)
    live = await v2api.compute_v2(emp2, MONTH, use_snapshot=False)
    check("8g the live recalculation really did change (proving the snapshot held)",
          live["learning_weeks"] != frozen["learning_weeks"]
          or live["money"]["eligible_gross"] != frozen["money"]["eligible_gross"], True)
    again = await v2api.snapshot_month(MONTH, {"full_name": "acceptance", "id": "test"})
    count = await db.brsf_v2_results.count_documents({"employee_id": eid, "month": MONTH})
    check("8h repeated snapshotting creates no duplicate record", count, 1)
    check("8i snapshot run reports a monetary completeness flag",
          "monetary_complete" in again, True)

    await db.employees.delete_many({"team": {"$in": ["Acceptance", "Acceptance-Moved"]}})
    await db.leaves.delete_many({"reason": "acceptance-validity"})
    await db.brsf_star_lines.delete_many({"employee_id": eid})
    await db.brsf_v2_results.delete_many({"employee_id": eid})
    await db.brsf_employee_salaries.delete_many({"employee_id": eid})
    await db.attendance.delete_many({"employee_id": eid})

    print("\n" + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
