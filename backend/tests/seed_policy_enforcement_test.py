"""Seed an ISOLATED local test DB for mandatory policy-acknowledgement enforcement."""
import asyncio, hashlib, os, uuid
from datetime import datetime, timezone
import motor.motor_asyncio as m
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
cl = m.AsyncIOMotorClient(os.environ['MONGO_URL'])
db = cl[os.environ['DB_NAME']]
assert os.environ['DB_NAME'].endswith('_test'), "refusing to seed a non-test DB"

sha = lambda p: hashlib.sha256(p.encode()).hexdigest()
now = lambda: datetime.now(timezone.utc).isoformat()


def content(title):
    return {"overview": f"{title} overview", "sections": [{"title": title, "text": "Body text"}]}


async def main():
    for c in ("users", "employees", "departments", "teams", "policies", "policy_acknowledgements",
              "policy_versions", "policy_views", "policy_ack_records", "settings", "notifications"):
        await db[c].delete_many({})

    await db.users.insert_one({"id": str(uuid.uuid4()), "username": "admin", "email": "admin@test.local",
                               "password_hash": sha("HrAdmin@2109"), "name": "HR Admin", "role": "hr",
                               "is_active": True, "is_first_login": False, "created_at": now()})

    d_research = str(uuid.uuid4()); d_product = str(uuid.uuid4()); d_support = str(uuid.uuid4())
    await db.departments.insert_many([
        {"id": d_research, "name": "Research Unit", "created_at": now()},
        {"id": d_product, "name": "Product", "created_at": now()},
        {"id": d_support, "name": "Support Staff", "created_at": now()},
    ])

    # Policies: 2 global (all departments) + 1 Research-only + 1 Product-only
    pol = {}
    specs = [("pol-global-1", "Code of Conduct", "all", []),
             ("pol-global-2", "Leave Policy", "all", []),
             ("pol-research", "Lab Safety Policy", "selected", [d_research]),
             ("pol-product", "Release Policy", "selected", [d_product])]
    for pid, name, mode, depts in specs:
        doc = {"id": pid, "name": name, "category": "General", "version": "1.0",
               "applicability_mode": mode, "applicable_departments": depts,
               "content": content(name), "effective_date": "2025-01-01",
               "created_at": now(), "updated_at": now()}
        await db.policies.insert_one(doc)
        pol[pid] = doc

    def emp(code, name, dept):
        eid = str(uuid.uuid4())
        return eid, {"id": eid, "emp_id": code, "custom_employee_id": code, "full_name": name,
                     "official_email": f"{code.lower()}@example.com", "department": dept,
                     "team": "T1", "designation": "Associate", "employee_status": "Active",
                     "date_of_joining": "2025-01-01", "office_location": "Chennai",
                     "login_enabled": True, "is_deleted": False, "created_at": now(), "updated_at": now()}

    out = {}
    for code, name, dept, user in [
        ("PT001", "All Acked Legacy", "Research Unit", "allacked"),
        ("PT002", "Partial Acked", "Research Unit", "partial"),
        ("PT003", "None Acked", "Research Unit", "noneacked"),
        ("PT004", "No Policies", "Support Staff", "nopolicy"),
        ("PT005", "Dept Mover", "Research Unit", "mover"),
    ]:
        eid, doc = emp(code, name, dept)
        await db.employees.insert_one(doc)
        await db.users.insert_one({"id": str(uuid.uuid4()), "username": user, "email": doc["official_email"],
                                   "password_hash": sha("Test@1234"), "name": name, "role": "employee",
                                   "employee_id": eid, "is_active": True, "is_first_login": False,
                                   "created_at": now()})
        out[code] = eid

    def legacy(pid, eid, code, name):
        return {"id": str(uuid.uuid4()), "policy_id": pid, "policy_name": pol[pid]["name"],
                "employee_id": eid, "employee_name": name, "employee_code": code,
                "department": "Research Unit", "acknowledged_at": "2026-03-15T10:20:00+05:30",
                "statement": "I confirm that I have read and acknowledged this policy."}

    # PT001: legacy acks for all 3 applicable policies (2 global + research)
    await db.policy_acknowledgements.insert_many([
        legacy("pol-global-1", out["PT001"], "PT001", "All Acked Legacy"),
        legacy("pol-global-2", out["PT001"], "PT001", "All Acked Legacy"),
        legacy("pol-research", out["PT001"], "PT001", "All Acked Legacy"),
    ])
    # PT002: 2 of 3
    await db.policy_acknowledgements.insert_many([
        legacy("pol-global-1", out["PT002"], "PT002", "Partial Acked"),
        legacy("pol-global-2", out["PT002"], "PT002", "Partial Acked"),
    ])
    # PT005 (mover): all 3 Research-era policies acknowledged
    await db.policy_acknowledgements.insert_many([
        legacy("pol-global-1", out["PT005"], "PT005", "Dept Mover"),
        legacy("pol-global-2", out["PT005"], "PT005", "Dept Mover"),
        legacy("pol-research", out["PT005"], "PT005", "Dept Mover"),
    ])
    print("seeded", {"departments": {"research": d_research, "product": d_product, "support": d_support}, "employees": out})

asyncio.run(main())
