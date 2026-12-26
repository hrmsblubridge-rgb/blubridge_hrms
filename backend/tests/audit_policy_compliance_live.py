"""READ-ONLY live compliance audit. Opens no writes: every call below only reads."""
import asyncio
import sys

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
sys.path.insert(0, '/app/backend')


async def main():
    import server
    import policy_compliance as pc
    import module_visibility
    from motor.motor_asyncio import AsyncIOMotorClient
    # Bind a client to this script's event loop, then point every module at it.
    client = AsyncIOMotorClient(server.os.environ['MONGO_URL'])
    db = client[server.os.environ['DB_NAME']]
    server.db = db
    module_visibility.db = db
    pc._deps["db"] = db
    print(f"DB: {server.os.environ['DB_NAME']} | enforcement: {pc.enabled()}")

    policies = await db.policies.find({}, {"_id": 0, "content": 0}).to_list(200)
    employees = await db.employees.find(
        {"is_deleted": {"$ne": True}, "employee_status": {"$ne": "Inactive"}},
        {"_id": 0, "id": 1, "full_name": 1, "department": 1, "employment_type": 1,
         "confirmation_date": 1}).to_list(5000)

    bad = []
    pending_total = 0
    for idx, emp in enumerate(employees, 1):
        if idx % 10 == 0:
            print(f"  … {idx}/{len(employees)} employees checked", flush=True)
        user = {"role": "employee", "employee_id": emp["id"], "id": emp["id"]}
        visible = [p["id"] for p in policies
                   if await server._is_policy_visible_to_user(p["id"], user, policy=p)]
        pending = [p["policy_id"] for p in await pc.pending_for_user(user)]
        pending_total += len(pending)
        invisible = set(pending) - set(visible)
        if invisible:
            bad.append((emp.get("full_name"), emp.get("department"), sorted(invisible)))
    print(f"active employees: {len(employees)} | policies: {len(policies)}")
    print(f"employees with a requirement they cannot see: {len(bad)}")
    for row in bad[:10]:
        print("   ", row)
    print(f"total pending acknowledgements across the company: {pending_total}")

    star = await server._eligible_employees_for_policy(server.STAR_REWARD_POLICY_ID)
    print(f"Star Reward Policy audience: {len(star)} employees")
    offenders = [e["full_name"] for e in star
                 if server._norm_employment_type(e.get("employment_type")) != "fulltime"
                 or e.get("department") != server.STAR_REWARD_POLICY_DEPARTMENT
                 or not e.get("confirmation_date")]
    print(f"Star audience members failing the mandatory rule: {len(offenders)} {offenders[:5]}")


asyncio.run(main())
