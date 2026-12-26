"""Seed synthetic employees + an HR login into the ISOLATED paid-leave test DB.

Used only for the browser walkthrough. Refuses to run outside a *_test database.
"""
import asyncio
import os
import sys
import uuid

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
sys.path.insert(0, '/app/backend')

TEST_PASSWORD = os.environ.get("PAID_LEAVE_TEST_PASSWORD", "IsolatedTest#2026")


async def main():
    from motor.motor_asyncio import AsyncIOMotorClient
    import server

    db_name = os.environ['DB_NAME']
    if not db_name.endswith('_test'):
        print(f"REFUSED: seeding is only allowed on an isolated database (got {db_name}).")
        return 2
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[db_name]
    for coll in ("employees", "users", "leaves", "paid_leave_history", "paid_leave_awards",
                 "paid_leave_periods", "paid_leave_exports", "paid_leave_receipts",
                 "paid_leave_generation", "paid_leave_expiry"):
        await db[coll].delete_many({})

    people = [
        ("Aarthi Raman", "Research A", "2026-02-10", "Full-time", "Active"),
        ("Bhuvan Krishna", "Research A", "2026-03-01", "Full-time", "Active"),
        ("Chandra Lekha", "Research B", "2026-01-15", "Full-time", "Active"),
        ("Dinesh Kumar", "Support", "2026-05-20", "Full-time", "Active"),
        ("Esha Nair", "Research B", "2026-12-15", "Full-time", "Active"),   # newly confirmed
        ("Farid Ahmed", "Research A", None, "Full-time", "Active"),          # unconfirmed
        ("Gita Menon", "Research B", "2026-04-01", "Intern", "Active"),      # intern
        ("Hari Prasad", "Support", "2026-02-01", "Full-time", "Inactive"),   # inactive
    ]
    for i, (name, team, confirmed, etype, status) in enumerate(people, start=1):
        await db.employees.insert_one({
            "id": f"seed-{i:03d}", "custom_employee_id": f"TST{i:03d}", "full_name": name,
            "employment_type": etype, "employee_status": status, "confirmation_date": confirmed,
            "date_of_joining": "2025-06-01", "team": team, "department": "Research Unit",
            "available_paid_leave": 0.0, "is_deleted": False,
            "official_email": f"seed{i}@example.invalid",
        })

    await db.users.insert_one({
        "id": str(uuid.uuid4()), "username": "hrtest", "email": "hrtest@example.invalid",
        "full_name": "HR Tester", "role": "hr", "is_active": True,
        "password_hash": server.hash_password(TEST_PASSWORD),
        "created_at": server.get_ist_now().isoformat(),
    })
    print(f"Seeded {len(people)} employees and the isolated HR login into {db_name}.")
    return 0


sys.exit(asyncio.run(main()))
