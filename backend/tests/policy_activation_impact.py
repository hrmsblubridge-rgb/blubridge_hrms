"""READ-ONLY activation impact report for the policy acknowledgement gate.

Reads the production connection from backend/.env.atlas.bak, performs only find/count
queries, prints aggregate counts (no names / emails). Never writes.
usage: python tests/policy_activation_impact.py
"""
import asyncio
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

BAK = os.path.join(os.path.dirname(__file__), "..", ".env.atlas.bak")


def _env(key):
    m = re.search(rf'^{key}=["\']?(.*?)["\']?$', open(BAK).read(), re.M)
    return m.group(1)


async def main():
    import server
    import module_visibility
    prod = AsyncIOMotorClient(_env("MONGO_URL"))[_env("DB_NAME")]
    server.db = prod
    module_visibility.db = prod
    hidden = server.HIDDEN_POLICIES
    policies = await prod.policies.find({"id": {"$nin": list(hidden)}, "withdrawn": {"$ne": True}},
                                        {"_id": 0, "content": 0}).to_list(100)
    emps = await prod.employees.find({"is_deleted": {"$ne": True}, "employee_status": {"$ne": "Inactive"}},
                                     {"_id": 0, "id": 1, "department": 1, "employee_status": 1}).to_list(5000)
    per_policy, per_emp, per_dept, no_module = Counter(), [], Counter(), 0
    legacy_covered = 0
    for e in emps:
        user = {"role": "employee", "employee_id": e["id"], "department": e.get("department")}
        if not await module_visibility.check_module_access(user, "policies"):
            no_module += 1
            continue
        n = 0
        for p in policies:
            if await server._is_policy_visible_to_user(p["id"], user, policy=p):
                n += 1
                per_policy[p["id"]] += 1
                if await prod.policy_acknowledgements.find_one({"policy_id": p["id"], "employee_id": e["id"]}, {"_id": 1}):
                    legacy_covered += 1
        per_emp.append(n)
        per_dept[e.get("department") or "(none)"] += 1
    admins = await prod.users.find({"role": {"$in": list(server.ALL_ADMIN_ROLES)}, "is_active": {"$ne": False}},
                                   {"_id": 0, "role": 1, "employee_id": 1}).to_list(500)
    print("employees_gated (not deleted, status != Inactive):", len(emps), dict(Counter(e.get("employee_status") for e in emps)))
    print("policies_module_hidden_for (not gated):", no_module)
    print("published_policies_considered:", len(policies), "| hidden (never required):", sorted(hidden))
    print("acknowledgements_required_on_activation:", sum(per_emp),
          "| per employee min/max:", (min(per_emp), max(per_emp)) if per_emp else None)
    print("of which had an old timestamp-only ack (not accepted as evidence):", legacy_covered)
    print("employees_per_policy:", dict(per_policy))
    print("employees_per_department:", dict(per_dept))
    print("legacy_ack_records (kept, untouched):", await prod.policy_acknowledgements.count_documents({}))
    roles = Counter((a["role"], bool(a.get("employee_id"))) for a in admins)
    print("admin_accounts (role, has_employee_record) -> count:", dict(roles))
    hr_free = sum(1 for a in admins if a["role"] == "hr" and not a.get("employee_id"))
    print("HR accounts never restricted (no employee record):", hr_free,
          "-> lockout risk:", "LOW" if hr_free else "HIGH (no unrestricted HR account)")


asyncio.run(main())
