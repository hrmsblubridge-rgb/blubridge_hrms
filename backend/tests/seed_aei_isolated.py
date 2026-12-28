"""Seeds the isolated hrms_aei_test database with synthetic users and employees.

Used only for browser verification of the Employee Management / onboarding
enhancements. Never points at the live database.
"""
import asyncio
import hashlib
import os
import sys
import uuid
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

TEST_DB = "hrms_aei_test"
H = lambda p: hashlib.sha256(p.encode()).hexdigest()  # noqa: E731
DEPTS = ["Engineering", "Human Resources", "Finance", "Operations", "Marketing", "Design"]
TEAMS = {"Engineering": ["Platform", "Mobile", "Quality Assurance", "Data Engineering"],
         "Human Resources": ["Talent Acquisition", "HR Operations"],
         "Finance": ["Accounts Payable", "Payroll"],
         "Operations": ["Facilities", "Logistics"],
         "Marketing": ["Brand", "Performance Marketing"],
         "Design": ["Product Design", "Brand Design"]}
DESIGS = ["Software Engineer", "Senior Software Engineer", "Engineering Manager",
          "HR Executive", "HR Manager", "Finance Analyst", "Operations Executive",
          "Marketing Specialist", "Product Designer", "Quality Analyst", "Intern"]


async def main():
    client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    db = client[TEST_DB]
    assert db.name != "hrms_blubridge"
    for c in ("users", "employees", "onboarding", "onboarding_documents", "departments",
              "teams", "designations", "employee_info_submissions", "employee_info_fields",
              "employee_info_access_audit", "notifications"):
        await db[c].delete_many({})

    for d in DEPTS:
        await db.departments.insert_one({"id": str(uuid.uuid4()), "name": d, "is_active": True})
        for t in TEAMS[d]:
            await db.teams.insert_one({"id": str(uuid.uuid4()), "name": t, "department": d,
                                       "is_active": True})
    for d in DESIGS:
        await db.designations.insert_one({"id": str(uuid.uuid4()), "name": d, "is_active": True})

    employees = []
    for i, (name, dept, desig) in enumerate([
        ("Aarthi Krishnan", "Engineering", "Engineering Manager"),
        ("Bharath Kumar", "Engineering", "Senior Software Engineer"),
        ("Chitra Devi", "Human Resources", "HR Manager"),
        ("Dinesh Raj", "Finance", "Finance Analyst"),
        ("Esha Nair", "Design", "Product Designer"),
        ("Farhan Ali", "Engineering", "Software Engineer"),
    ], start=1):
        emp = {
            "id": f"aei-emp-{i}", "emp_id": f"BB{1000 + i}", "full_name": name,
            "official_email": f"user{i}@test.local", "date_of_joining": "2024-04-01",
            "employment_type": "Full-Time", "employee_status": "Active", "designation": desig,
            "department": dept, "team": TEAMS[dept][0], "work_location": "Chennai",
            "is_deleted": False, "created_at": datetime.now().isoformat(),
        }
        employees.append(emp)
        await db.employees.insert_one(emp)

    await db.users.insert_many([
        {"id": "aei-admin", "username": "aeiadmin", "email": "aeiadmin@test.local",
         "password_hash": H("Test@12345"), "name": "Isolated HR Admin", "role": "hr",
         "employee_id": "aei-emp-3", "onboarding_status": "approved", "is_first_login": False,
         "is_active": True, "created_at": datetime.now()},
        {"id": "aei-user", "username": "aeiuser", "email": "user6@test.local",
         "password_hash": H("Test@12345"), "name": "Farhan Ali", "role": "employee",
         "employee_id": "aei-emp-6", "department": "Engineering", "team": "Platform",
         "onboarding_status": "pending", "is_first_login": False, "is_active": True,
         "created_at": datetime.now()},
    ])

    # The new joinee has every required document except the photograph.
    await db.onboarding.insert_one({"id": str(uuid.uuid4()), "employee_id": "aei-emp-6",
                                    "status": "in_progress",
                                    "created_at": datetime.now().isoformat()})
    for t in ("aadhaar_card", "pan_card", "education"):
        await db.onboarding_documents.insert_one({
            "id": str(uuid.uuid4()), "employee_id": "aei-emp-6", "document_type": t,
            "status": "uploaded", "file_url": "https://example.test/doc.pdf",
            "file_name": f"{t}.pdf", "uploaded_at": datetime.now().isoformat()})

    # The Additional Information field definitions are seeded here too, so the form is
    # never empty straight after a re-seed (the backend only seeds them at startup).
    import employee_additional_info as aei
    aei.D.update({"db": db, "get_ist_now": datetime.now})
    await aei.seed_fields()

    print("seeded", TEST_DB, "- employees:", len(employees),
          "- info fields:", await db[aei.FIELDS].count_documents({}))
    client.close()


asyncio.run(main())
