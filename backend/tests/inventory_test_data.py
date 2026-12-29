"""READ-ONLY inventory of synthetic test records in the operational database.

Identifies candidates by provenance (fixture-specific identifiers, missing master-data
fields, references from files under backend/tests), never by name alone, and counts every
dependent record. Writes the inventory to /app/memory/test_data_inventory.json.
"""
import asyncio
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

# Fixture signatures proven by reading the test scripts that created them.
FIXTURE_EMP_PREFIXES = ("PL-", "AP-", "SYN", "BLD", "AEI-")
FIXTURE_USERNAMES = ("aeiadmin", "aeiuser", "syntest", "bldtest")
EMPLOYEE_KEYS = ("employee_id", "emp_id", "employee", "user_id", "staff_id")


async def main():
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    report = {"database": db.name, "candidates": [], "ambiguous": [], "dependents": {}}

    employees = await db.employees.find({}, {"_id": 0}).to_list(500)
    candidates, ambiguous = [], []
    for e in employees:
        cid = str(e.get("custom_employee_id") or "")
        emp_code = str(e.get("emp_id") or e.get("employee_id") or "")
        reasons = []
        if cid.startswith(FIXTURE_EMP_PREFIXES):
            reasons.append(f"fixture identifier {cid}")
        if not emp_code and not e.get("official_email"):
            reasons.append("no employee code and no official email (never created through HR)")
        if not e.get("designation"):
            reasons.append("no designation")
        if cid.startswith(FIXTURE_EMP_PREFIXES) and len(reasons) >= 2:
            candidates.append({**{k: e.get(k) for k in
                                  ("id", "custom_employee_id", "full_name", "department",
                                   "date_of_joining", "is_deleted")},
                               "reasons": reasons})
        elif re.search(r"\btest\b|synthetic|dummy|fixture", str(e.get("full_name") or ""), re.I):
            ambiguous.append({"id": e.get("id"), "full_name": e.get("full_name"),
                              "emp_id": emp_code, "why": "name looks synthetic but no fixture "
                                                         "identifier was found"})

    report["candidates"] = candidates
    report["ambiguous"] = ambiguous
    ids = [c["id"] for c in candidates]

    # Dependents in every collection that references an employee.
    per_collection = defaultdict(int)
    for name in sorted(await db.list_collection_names()):
        if name == "employees":
            continue
        for key in EMPLOYEE_KEYS:
            n = await db[name].count_documents({key: {"$in": ids}})
            if n:
                per_collection[f"{name}.{key}"] += n
    report["dependents"] = dict(per_collection)

    # Users linked to the candidates, plus any fixture login accounts.
    linked_users = await db.users.find({"$or": [{"employee_id": {"$in": ids}},
                                                {"username": {"$in": list(FIXTURE_USERNAMES)}}]},
                                       {"_id": 0, "id": 1, "username": 1, "role": 1,
                                        "employee_id": 1}).to_list(50)
    report["users"] = linked_users

    # Form-builder fields that are not part of the seeded set.
    report["custom_info_fields"] = await db.employee_info_fields.find(
        {"seeded": {"$ne": True}}, {"_id": 0, "id": 1, "label": 1, "type": 1,
                                    "created_at": 1, "created_by_name": 1}).to_list(50)

    out = "/app/memory/test_data_inventory.json"
    with open(out, "w") as fh:
        json.dump(report, fh, indent=2, default=str)

    print(f"database              : {db.name}")
    print(f"employees inspected   : {len(employees)}")
    print(f"confirmed synthetic   : {len(candidates)}")
    for c in candidates:
        print(f"  - {c['full_name']} ({c['custom_employee_id']}) :: {'; '.join(c['reasons'])}")
    print(f"ambiguous (retained)  : {len(ambiguous)}")
    for a in ambiguous:
        print(f"  - {a['full_name']} ({a['emp_id'] or 'no code'}) :: {a['why']}")
    print("dependents:")
    for k, v in sorted(per_collection.items()):
        print(f"  {k:45s} {v}")
    print("fixture/linked user accounts:", linked_users)
    print("non-seeded form fields:", report["custom_info_fields"])
    print("inventory written to", out)


asyncio.run(main())
