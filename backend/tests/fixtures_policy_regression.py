"""Seed/cleanup synthetic regression fixtures on the LOCAL test_database only.

usage: python tests/fixtures_policy_regression.py seed <admin_password> [ack]
       python tests/fixtures_policy_regression.py clean
Every record carries test_fixture="PAREG" so cleanup touches nothing else.
"""
import hashlib
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
assert "localhost" in os.environ["MONGO_URL"] and os.environ["DB_NAME"] == "test_database"
db = MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
TAG = {"test_fixture": "PAREG"}
H = lambda p: hashlib.sha256(p.encode()).hexdigest()  # noqa: E731
NOW = datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat()
DEPTS = ["Research Unit", "Support Staff", "Vigilance", "Business & Product"]
PEOPLE = [  # username, password, name, department, team, designation
    ("user", "pass123", "PAREG Regular User", "Business & Product", "Product Team", "Analyst"),
    ("test.employee", "test123", "PAREG Test Employee", "Research Unit", "Research Team", "AI Research scientist"),
    ("madhan.s", "Vigil@123", "PAREG Madhan", "Vigilance", "Vigilance", "Vigilance"),
    ("dinesh.t", "Vigil@123", "PAREG Dinesh", "Vigilance", "Vigilance", "Vigilance"),
]


def seed(admin_pwd: str, ack: bool):
    clean(quiet=True)
    for name in DEPTS:
        if not db.departments.find_one({"name": name}):
            db.departments.insert_one({"id": f"PAREG_dept_{uuid.uuid4().hex[:6]}", "name": name, "is_deleted": False, **TAG})
    for i, (u, p, name, dept, team, desig) in enumerate(PEOPLE, 1):
        eid = f"PAREG_emp_{i}"
        if u == "user" and os.environ.get("PAREG_USER_PWD"):
            p = os.environ["PAREG_USER_PWD"]
        db.employees.insert_one({"id": eid, "emp_id": f"PAREG{i:03d}", "custom_employee_id": f"PAREG{i:03d}",
                                 "full_name": name, "department": dept, "team": team, "designation": desig,
                                 "employee_status": "Active", "is_deleted": False,
                                 "official_email": f"{u}@pareg.invalid", "created_at": NOW, **TAG})
        db.users.insert_one({"id": f"PAREG_user_{i}", "username": u, "email": f"{u}@pareg.invalid",
                             "password_hash": H(p), "name": name, "role": "employee", "employee_id": eid,
                             "department": dept, "team": team, "is_active": True, "onboarding_status": "approved",
                             "is_first_login": False, "created_at": NOW, **TAG})
        if ack:  # fixture employees start fully compliant with the current published versions
            for pol in db.policies.find({"current_version_id": {"$exists": True}}):
                db.policy_ack_records.insert_one({"id": str(uuid.uuid4()), "policy_id": pol["id"], "employee_id": eid,
                                                  "policy_version_id": pol["current_version_id"],
                                                  "policy_version": pol.get("version"), "acknowledged_at": NOW,
                                                  "ack_source": "test_fixture", **TAG})
    db.users.update_one({"username": "admin"}, {"$set": {"password_hash": H(admin_pwd)}})
    print("seeded", len(PEOPLE), "employees; ack" if ack else "")


def clean(quiet=False):
    emp_ids = [e["id"] for e in db.employees.find(TAG, {"id": 1})]
    user_ids = [u["id"] for u in db.users.find(TAG, {"id": 1})]
    out = {
        "acks": db.policy_ack_records.delete_many({"employee_id": {"$in": emp_ids}}).deleted_count,
        "views": db.policy_views.delete_many({"employee_id": {"$in": emp_ids}}).deleted_count,
        "sessions": db.auth_sessions.delete_many({"user_id": {"$in": user_ids}}).deleted_count,
        "users": db.users.delete_many(TAG).deleted_count,
        "employees": db.employees.delete_many(TAG).deleted_count,
        "departments": db.departments.delete_many(TAG).deleted_count,
    }
    db.users.update_one({"username": "admin"}, {"$set": {"password_hash": H("pass123")}})
    if not quiet:
        print("cleaned", out)


if __name__ == "__main__":
    if sys.argv[1] == "seed":
        seed(sys.argv[2], len(sys.argv) > 3 and sys.argv[3] == "ack")
    else:
        clean()
