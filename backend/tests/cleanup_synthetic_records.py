"""Removes the positively verified synthetic employees created by the payroll fixtures.

Safety: it re-verifies every record against its fixture provenance, writes a full recovery
backup first, deletes ONLY by explicit id, and records the removal in the existing
employee_deletion_audit trail. It never drops a collection and never deletes by name.

Run with --apply to perform the deletion; without it, it only reports.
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

PREFIXES = ("PL-", "AP-")
BACKUP_DIR = "/app/memory/backups"


async def main(apply: bool):
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]

    # Re-verify provenance: a fixture identifier AND no HR-issued employee code AND no
    # official email. A genuine employee always has an employee code.
    rows = await db.employees.find({"custom_employee_id": {"$regex": r"^(PL|AP)-"}},
                                   {"_id": 0}).to_list(100)
    confirmed = [r for r in rows
                 if str(r.get("custom_employee_id", "")).startswith(PREFIXES)
                 and not (r.get("emp_id") or r.get("employee_id"))
                 and not r.get("official_email")
                 and not r.get("designation")]
    ids = [r["id"] for r in confirmed]
    print(f"database: {db.name} | fixture-prefixed: {len(rows)} | confirmed synthetic: {len(ids)}")
    for r in confirmed:
        print(f"  - {r['full_name']} ({r['custom_employee_id']}) id={r['id']}")
    if len(rows) != len(confirmed):
        print("STOPPING: a fixture-prefixed record did not satisfy every provenance rule.")
        return
    if not ids:
        print("Nothing to remove.")
        return

    # Collect every dependent record before touching anything.
    dependents = {}
    for name in sorted(await db.list_collection_names()):
        if name == "employees":
            continue
        for key in ("employee_id", "emp_id", "employee", "user_id", "staff_id"):
            docs = await db[name].find({key: {"$in": ids}}, {"_id": 0}).to_list(1000)
            if docs:
                dependents.setdefault(f"{name}|{key}", []).extend(docs)
    print("dependents:", {k: len(v) for k, v in dependents.items()} or "none")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(BACKUP_DIR, exist_ok=True)
    backup_path = f"{BACKUP_DIR}/synthetic_cleanup_{stamp}.json"
    with open(backup_path, "w") as fh:
        json.dump({"database": db.name, "created_at": datetime.now().isoformat(),
                   "employees": confirmed, "dependents": dependents}, fh, indent=2, default=str)
    print("recovery backup:", backup_path)

    if not apply:
        print("\nDRY RUN — nothing was deleted. Re-run with --apply to remove these records.")
        return

    removed = {}
    for ref, docs in dependents.items():
        name, key = ref.split("|")
        res = await db[name].delete_many({key: {"$in": ids}})
        removed[ref] = res.deleted_count
    res = await db.employees.delete_many({"id": {"$in": ids}})
    removed["employees"] = res.deleted_count

    await db.employee_deletion_audit.insert_one({
        "id": f"synthetic-cleanup-{stamp}",
        "action": "synthetic_test_data_cleanup",
        "reason": "Verified synthetic payroll fixture records removed on request",
        "employee_ids": ids,
        "employee_names": sorted({r["full_name"] for r in confirmed}),
        "removed": removed,
        "backup_file": backup_path,
        "performed_at": datetime.now().isoformat(),
        "performed_by": "maintenance_script",
    })
    print("removed:", removed)
    print("audit entry written to employee_deletion_audit")


asyncio.run(main("--apply" in sys.argv))
