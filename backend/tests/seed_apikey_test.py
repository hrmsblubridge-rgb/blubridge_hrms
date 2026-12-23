"""Seed an ISOLATED local test DB for API Key Management testing."""
import asyncio, hashlib, os, uuid
from datetime import datetime, timezone
import motor.motor_asyncio as m
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
cl = m.AsyncIOMotorClient(os.environ['MONGO_URL'])
db = cl[os.environ['DB_NAME']]
assert os.environ['DB_NAME'].endswith('_test'), "refusing to seed a non-test DB"


def sha(p):
    return hashlib.sha256(p.encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


async def main():
    await db.users.delete_many({})
    await db.employees.delete_many({})
    await db.departments.delete_many({})
    await db.teams.delete_many({})
    await db.designations.delete_many({})
    await db.office_locations.delete_many({})
    await db.api_keys.delete_many({})
    await db.api_key_usage.delete_many({})
    await db.automation_idempotency.delete_many({})
    await db.automation_notifications.delete_many({})
    await db.notifications.delete_many({})

    await db.users.insert_one({
        "id": str(uuid.uuid4()), "username": "admin", "email": "admin@test.local",
        "password_hash": sha("HrAdmin@2109"), "name": "HR Admin", "role": "hr",
        "is_active": True, "is_first_login": False, "onboarding_status": "approved",
        "created_at": now(),
    })
    await db.users.insert_one({
        "id": str(uuid.uuid4()), "username": "sysadmin", "email": "sys@test.local",
        "password_hash": sha("pass123"), "name": "System Admin", "role": "system_admin",
        "is_active": True, "is_first_login": False, "onboarding_status": "approved",
        "created_at": now(),
    })

    await db.departments.insert_one({"id": str(uuid.uuid4()), "name": "Research Unit", "created_at": now()})
    await db.departments.insert_one({"id": str(uuid.uuid4()), "name": "Support Staff", "created_at": now()})
    await db.teams.insert_one({"id": str(uuid.uuid4()), "name": "Framework - Parallelism",
                               "department": "Research Unit", "member_count": 0, "created_at": now()})
    await db.teams.insert_one({"id": str(uuid.uuid4()), "name": "Facilities",
                               "department": "Support Staff", "member_count": 0, "created_at": now()})
    await db.designations.insert_one({"id": str(uuid.uuid4()), "name": "Research Associate", "created_at": now()})
    await db.office_locations.insert_one({"id": str(uuid.uuid4()), "name": "Chennai", "created_at": now()})

    # existing ACTIVE employee + login account (for reissue / duplicate tests)
    emp_id = str(uuid.uuid4())
    await db.employees.insert_one({
        "id": emp_id, "emp_id": "EMP0001", "custom_employee_id": "BB900",
        "full_name": "Existing Active", "official_email": "existing.active@example.com",
        "department": "Research Unit", "team": "Framework - Parallelism",
        "designation": "Research Associate", "employee_status": "Active",
        "date_of_joining": "2025-01-01", "office_location": "Chennai",
        "employment_type": "Full-Time", "login_enabled": True, "is_deleted": False,
        "created_at": now(), "updated_at": now(),
    })
    await db.users.insert_one({
        "id": str(uuid.uuid4()), "username": "existing.active", "email": "existing.active@example.com",
        "password_hash": sha("old@1234"), "name": "Existing Active", "role": "employee",
        "employee_id": emp_id, "is_active": True, "is_first_login": False, "created_at": now(),
    })

    # existing INACTIVE employee (credential reissue must be denied)
    emp2 = str(uuid.uuid4())
    await db.employees.insert_one({
        "id": emp2, "emp_id": "EMP0002", "custom_employee_id": "BB901",
        "full_name": "Already Relieved", "official_email": "relieved.one@example.com",
        "department": "Research Unit", "team": "Framework - Parallelism",
        "designation": "Research Associate", "employee_status": "Inactive",
        "inactive_type": "Relieved", "inactive_date": "2026-01-10",
        "date_of_joining": "2024-01-01", "office_location": "Chennai",
        "login_enabled": False, "is_deleted": False, "created_at": now(), "updated_at": now(),
    })

    # employee to deactivate
    emp3 = str(uuid.uuid4())
    await db.employees.insert_one({
        "id": emp3, "emp_id": "EMP0003", "custom_employee_id": "BB902",
        "full_name": "To Be Deactivated", "official_email": "deact.target@example.com",
        "department": "Research Unit", "team": "Framework - Parallelism",
        "designation": "Research Associate", "employee_status": "Active",
        "date_of_joining": "2025-06-01", "office_location": "Chennai",
        "login_enabled": True, "is_deleted": False, "created_at": now(), "updated_at": now(),
    })
    await db.users.insert_one({
        "id": str(uuid.uuid4()), "username": "deact.target", "email": "deact.target@example.com",
        "password_hash": sha("old@1234"), "name": "To Be Deactivated", "role": "employee",
        "employee_id": emp3, "is_active": True, "is_first_login": False, "created_at": now(),
    })
    # history rows that must survive deactivation
    await db.attendance.delete_many({"employee_id": emp3})
    await db.attendance.insert_one({"id": str(uuid.uuid4()), "employee_id": emp3,
                                    "date": "2026-12-01", "status": "Present"})
    await db.leaves.delete_many({"employee_id": emp3})
    await db.leaves.insert_one({"id": str(uuid.uuid4()), "employee_id": emp3,
                                "leave_type": "Casual", "status": "Approved"})
    await db.it_assets.delete_many({"asset_id": "LAP-TEST-1"})
    await db.it_assets.insert_one({"id": str(uuid.uuid4()), "asset_id": "LAP-TEST-1",
                                   "category": "Laptop", "status": "Assigned",
                                   "assigned_to": {"employee_id": emp3, "name": "To Be Deactivated"}})

    print("seeded", {"active": emp_id, "inactive": emp2, "deactivate_target": emp3})

asyncio.run(main())
