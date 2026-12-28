"""Isolated-fixture helper: acknowledge every applicable policy for the TEST_PL_ /
seeded test employees so the policy gate does not block the paid-leave API suites.
Runs ONLY against a local isolated database (never the production Atlas cluster).
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient

URL = "mongodb://localhost:27017"
DB = sys.argv[1] if len(sys.argv) > 1 else "test_database"
assert URL.startswith("mongodb://localhost"), "isolated local database only"

db = MongoClient(URL)[DB]
ist = timezone(timedelta(hours=5, minutes=30))
now = datetime.now(ist).isoformat()

users = list(db.users.find({"role": "employee"}, {"_id": 0, "id": 1, "username": 1,
                                                  "employee_id": 1, "full_name": 1, "name": 1}))
policies = list(db.policies.find({}, {"_id": 0, "id": 1, "title": 1, "name": 1}))
made = 0
for u in users:
    emp = db.employees.find_one({"id": u.get("employee_id")}, {"_id": 0}) or {}
    for p in policies:
        if db.policy_acknowledgements.find_one({"user_id": u["id"], "policy_id": p["id"]}):
            continue
        db.policy_acknowledgements.insert_one({
            "id": str(uuid.uuid4()), "user_id": u["id"], "employee_id": u.get("employee_id"),
            "employee_name": u.get("full_name") or u.get("name"),
            "employee_code": emp.get("custom_employee_id") or emp.get("emp_id"),
            "department": emp.get("department"), "team": emp.get("team"),
            "designation": emp.get("designation"), "role": u.get("role"),
            "policy_id": p["id"], "policy_name": p.get("title") or p.get("name"),
            "acknowledged_at": now})
        made += 1
print(f"{DB}: acknowledged {made} policy row(s) for {len(users)} test employee(s)")
