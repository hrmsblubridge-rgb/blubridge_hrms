"""Second cleanup pass: synthetic module residue left by older test runs.

Removes ONLY records whose synthetic origin is proven by provenance, never by name alone:
  * tickets created by the onboarding ticket fixture (subject prefixed TEST_, fixture
    description, and the employee reference no longer exists);
  * onboarding notifications announcing employees that never existed;
  * a leftover test login account with an example.local address, no employee record and
    no dependent records anywhere;
  * a form-builder field left behind by a configuration trial (archived, never deleted,
    so it can be restored in one click).

A full recovery backup is written before anything is removed. Run with --apply.
"""
import asyncio
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

BACKUP_DIR = "/app/memory/backups"
SYNTHETIC_ANNOUNCED = ["Test Test", "Test User", "Test Skip Onboarding", "Shift Test User",
                       "Bypass Test User"]


async def main(apply: bool):
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    emp_ids = {e["id"] for e in await db.employees.find({}, {"_id": 0, "id": 1}).to_list(500)}
    plan, backup = {}, {}

    # 1. Fixture tickets -------------------------------------------------------------
    tickets = await db.tickets.find({"subject": {"$regex": r"^TEST_"}}, {"_id": 0}).to_list(100)
    tickets = [t for t in tickets
               if str(t.get("description", "")).startswith("Test ticket for")
               and t.get("employee_id") not in emp_ids]
    plan["tickets"] = [t["id"] for t in tickets]
    backup["tickets"] = tickets

    # 2. Onboarding notifications for employees that never existed --------------------
    notes = []
    for name in SYNTHETIC_ANNOUNCED:
        if await db.employees.count_documents({"full_name": name}):
            continue  # a real employee by that name exists: leave its notifications alone
        notes += await db.notifications.find(
            {"message": {"$regex": f"^(New employee {name} joining|{name} has been added)"}},
            {"_id": 0}).to_list(100)
    plan["notifications"] = [n["id"] for n in notes]
    backup["notifications"] = notes

    # 3. Leftover test login account ---------------------------------------------------
    users = []
    for u in await db.users.find({"email": {"$regex": r"@example\.(local|com)$"}},
                                 {"_id": 0}).to_list(50):
        if u.get("employee_id") in emp_ids:
            continue  # linked to a real employee: not synthetic
        dependents = 0
        for c in ("attendance", "leaves", "payslips", "star_rewards", "onboarding",
                  "onboarding_documents", "notifications", "policy_acknowledgements",
                  "employee_shifts", "late_requests", "asset_requests"):
            dependents += await db[c].count_documents(
                {"$or": [{"employee_id": u.get("employee_id")}, {"user_id": u["id"]}]})
        if dependents == 0:
            users.append(u)
    plan["users"] = [u["id"] for u in users]
    backup["users"] = users

    # 4. Form-builder trial field (archived, not deleted) --------------------------------
    trial_fields = []
    for f in await db.employee_info_fields.find({"seeded": {"$ne": True},
                                                 "archived": {"$ne": True}},
                                                {"_id": 0}).to_list(50):
        used = await db.employee_info_submissions.count_documents(
            {f"values.{f['id']}": {"$exists": True}})
        if used == 0 and str(f.get("label", "")).strip().lower() in ("test", "testing", "demo"):
            trial_fields.append(f)
    plan["employee_info_fields(archived)"] = [f["id"] for f in trial_fields]
    backup["employee_info_fields"] = trial_fields

    for key, ids in plan.items():
        print(f"{key:35s} {len(ids)}")
    if not any(plan.values()):
        print("Nothing to clean.")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(BACKUP_DIR, exist_ok=True)
    path = f"{BACKUP_DIR}/synthetic_module_residue_{stamp}.json"
    with open(path, "w") as fh:
        json.dump({"database": db.name, "created_at": datetime.now().isoformat(),
                   "records": backup}, fh, indent=2, default=str)
    print("recovery backup:", path)

    if not apply:
        print("\nDRY RUN — nothing was changed. Re-run with --apply.")
        return

    removed = {}
    if plan["tickets"]:
        removed["tickets"] = (await db.tickets.delete_many(
            {"id": {"$in": plan["tickets"]}})).deleted_count
    if plan["notifications"]:
        removed["notifications"] = (await db.notifications.delete_many(
            {"id": {"$in": plan["notifications"]}})).deleted_count
    if plan["users"]:
        removed["users"] = (await db.users.delete_many(
            {"id": {"$in": plan["users"]}})).deleted_count
    if plan["employee_info_fields(archived)"]:
        res = await db.employee_info_fields.update_many(
            {"id": {"$in": plan["employee_info_fields(archived)"]}},
            {"$set": {"archived": True, "active": False,
                      "archived_reason": "configuration trial removed during cleanup",
                      "archived_at": datetime.now().isoformat()}})
        removed["employee_info_fields(archived)"] = res.modified_count

    await db.employee_deletion_audit.insert_one({
        "id": f"synthetic-residue-cleanup-{stamp}",
        "action": "synthetic_test_data_cleanup",
        "reason": "Verified synthetic module residue removed on request",
        "removed": removed, "backup_file": path,
        "performed_at": datetime.now().isoformat(), "performed_by": "maintenance_script"})
    print("removed:", removed)


asyncio.run(main("--apply" in sys.argv))
