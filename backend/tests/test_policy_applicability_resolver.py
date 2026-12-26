"""Policy applicability resolver — ISOLATED verification of the two corrections.

1. The employee master record is the only source of applicability (a stale department on
   the user account must never decide which policies apply).
2. The Star Reward Policy reaches only active, confirmed, Full-time Research Unit employees.

Runs entirely against an isolated database; it never reads or writes the live HRMS data.
"""
import asyncio
import os
import sys
import uuid

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
os.environ['DB_NAME'] = 'hrms_policy_resolver_test'
os.environ['POLICY_ACK_ENFORCEMENT_ENABLED'] = 'true'
sys.path.insert(0, '/app/backend')

PASSED, FAILED = 0, []


def check(name, got, expected):
    global PASSED
    if got == expected:
        PASSED += 1
        print(f"PASS  {name}: {got}")
    else:
        FAILED.append(name)
        print(f"FAIL  {name}: got {got} expected {expected}")


async def main():
    import server
    import policy_compliance as pc

    assert server.os.environ['DB_NAME'].endswith('_test'), 'refusing to run outside an isolated DB'
    db = server.db
    emp_ids = []

    async def employee(**kw):
        emp = {"id": f"fx-{uuid.uuid4().hex[:8]}", "full_name": "Fixture Employee",
               "employee_status": "Active", "is_deleted": False, **kw}
        await db.employees.insert_one(dict(emp))
        emp_ids.append(emp["id"])
        return {"role": "employee", "employee_id": emp["id"]}

    # Departments are configured in Settings → Departments and referenced by id.
    for dept in ({"id": "fx-dept-ru", "name": "Research Unit"},
                 {"id": "fx-dept-ss", "name": "Support Staff"}):
        await db.departments.update_one({"id": dept["id"]}, {"$set": dept}, upsert=True)

    star_id = server.STAR_REWARD_POLICY_ID
    star_policy = {"id": star_id, "name": "Star Reward Policy", "current_version_id": "v1",
                   "version": "2026.9", "applicability_mode": "selected",
                   "applicable_departments": ["fx-dept-ru"]}
    ordinary = {"id": "fx_ordinary", "name": "Ordinary Policy", "current_version_id": "v1",
                "version": "1.0"}
    ru_only = {"id": "fx_ru", "name": "Research Unit only", "current_version_id": "v1",
               "applicability_mode": "selected", "applicable_departments": ["fx-dept-ru"]}
    support_only = {"id": "fx_support", "name": "Support Staff only", "current_version_id": "v1",
                    "applicability_mode": "selected", "applicable_departments": ["fx-dept-ss"]}
    for p in (star_policy, ordinary, ru_only, support_only):
        await db.policies.update_one({"id": p["id"]}, {"$set": p}, upsert=True)

    async def visible(policy, user):
        return await server._is_policy_visible_to_user(policy["id"], user, policy=policy)

    print("\n== 1. The employee record decides, never a stale account department ==")
    ru_intern = await employee(department="Research Unit", employment_type="Intern")
    stale = dict(ru_intern, department="Support Staff")
    check("1a a stale account department cannot hide an applicable policy",
          await visible(ru_only, stale), True)
    check("1b a stale account department cannot grant another department's policy",
          await visible(support_only, stale), False)
    check("1c the answer is identical without the stale field",
          await visible(ru_only, ru_intern), True)

    print("\n== 2. Star Reward Policy eligibility matrix ==")
    today = server.get_ist_now().date().isoformat()
    cases = [
        ("confirmed Full-time Research Unit",
         {"department": "Research Unit", "employment_type": "Full-time",
          "confirmation_date": "2026-04-01"}, True),
        ("confirmed today",
         {"department": "Research Unit", "employment_type": "Full-time",
          "confirmation_date": today}, True),
        ("a legacy 'Full-Time' spelling still qualifies",
         {"department": "Research Unit", "employment_type": "Full-Time",
          "confirmation_date": "2026-01-01"}, True),
        ("a future confirmation date",
         {"department": "Research Unit", "employment_type": "Full-time",
          "confirmation_date": "2027-06-01"}, False),
        ("a missing confirmation date",
         {"department": "Research Unit", "employment_type": "Full-time"}, False),
        ("an unreadable confirmation date",
         {"department": "Research Unit", "employment_type": "Full-time",
          "confirmation_date": "not-a-date"}, False),
        ("an intern", {"department": "Research Unit", "employment_type": "Intern",
                       "confirmation_date": "2026-01-01"}, False),
        ("a trainee", {"department": "Research Unit", "employment_type": "Trainee",
                       "confirmation_date": "2026-01-01"}, False),
        ("a contractor", {"department": "Research Unit", "employment_type": "Contract",
                          "confirmation_date": "2026-01-01"}, False),
        ("part-time is never read as full-time",
         {"department": "Research Unit", "employment_type": "Part-time",
          "confirmation_date": "2026-01-01"}, False),
        ("another department", {"department": "Business & Product",
                                "employment_type": "Full-time",
                                "confirmation_date": "2026-01-01"}, False),
        ("a missing department", {"employment_type": "Full-time",
                                  "confirmation_date": "2026-01-01"}, False),
        ("a missing employment type", {"department": "Research Unit",
                                       "confirmation_date": "2026-01-01"}, False),
        ("an inactive employee", {"department": "Research Unit", "employment_type": "Full-time",
                                  "confirmation_date": "2026-01-01",
                                  "employee_status": "Inactive"}, False),
    ]
    for label, fields, expected in cases:
        check(f"2 {label}", await visible(star_policy, await employee(**fields)), expected)

    print("\n== 3. No configuration can widen the Star Reward audience ==")
    wide = dict(star_policy, applicability_mode="all")
    intern = await employee(department="Research Unit", employment_type="Intern",
                            confirmation_date="2026-01-01")
    outsider = await employee(department="Support Staff", employment_type="Full-time",
                              confirmation_date="2026-01-01")
    confirmed = await employee(department="Research Unit", employment_type="Full-time",
                               confirmation_date="2026-02-01")
    check("3a all departments does not reach an intern", await visible(wide, intern), False)
    check("3b all departments does not reach another department",
          await visible(wide, outsider), False)
    unconfigured = {k: v for k, v in star_policy.items() if k != "applicability_mode"}
    check("3c an unconfigured Star Reward policy keeps the restriction",
          await visible(unconfigured, intern), False)
    check("3d an eligible employee still receives it when unconfigured",
          await visible(unconfigured, confirmed), True)

    print("\n== 4. Ordinary policies never acquire a confirmation requirement ==")
    check("4a an intern receives an ordinary policy", await visible(ordinary, intern), True)
    check("4b no confirmation date is needed for an ordinary policy",
          await visible(ordinary, await employee(department="Research Unit",
                                                 employment_type="Full-time")), True)
    check("4c a department-restricted ordinary policy ignores confirmation",
          await visible(ru_only, intern), True)
    check("4d another department is still excluded", await visible(ru_only, outsider), False)

    print("\n== 5. The visible list and the acknowledgement gate agree ==")
    policies = await db.policies.find({}, {"_id": 0, "content": 0}).to_list(50)
    invisible_requirements = 0
    for user in (intern, outsider, confirmed):
        emp = await db.employees.find_one({"id": user["employee_id"]}, {"_id": 0})
        listed = {p["id"] for p in policies if await visible(p, user)}
        pseudo = {"role": "employee", "department": emp.get("department"),
                  "employee_id": emp["id"]}
        gate = {p["id"] for p in await pc._active_policies()
                if await server._is_policy_visible_to_user(p["id"], pseudo, policy=p)}
        invisible_requirements += len(gate - listed)
    check("5a nobody has a requirement outside their visible list", invisible_requirements, 0)

    print("\n== 6. Administrators are unaffected ==")
    admin = {"role": "hr", "id": "fx-admin"}
    check("6a an admin still sees the Star Reward policy", await visible(star_policy, admin), True)
    check("6b an admin still sees a department-restricted policy",
          await visible(support_only, admin), True)

    print("\n== 8. Employment Types are a second group, combined with AND ==")
    ft_only = dict(ru_only, id="fx_ru_ft", employment_type_mode="selected",
                   applicable_employment_types=["Full-time"])
    await db.policies.update_one({"id": ft_only["id"]}, {"$set": ft_only}, upsert=True)
    check("8a a selected type reaches that type", await visible(ft_only, confirmed), True)
    check("8b a selected type excludes other types", await visible(ft_only, intern), False)
    check("8c the department group still applies alongside it",
          await visible(ft_only, outsider), False)
    two_types = dict(ordinary, id="fx_two", employment_type_mode="selected",
                     applicable_employment_types=["Full-time", "Intern"])
    check("8d several selected types are an OR within the group",
          [await visible(two_types, confirmed), await visible(two_types, intern),
           await visible(two_types, await employee(department="Research Unit",
                                                   employment_type="Contract"))],
          [True, True, False])
    check("8e all employment types reaches every type",
          await visible(dict(ordinary, employment_type_mode="all"), intern), True)
    check("8f a policy saved before this group existed is unchanged",
          await visible(ordinary, intern), True)
    no_type = await employee(department="Research Unit")
    check("8g an employee with no employment type is never swept into a selected type",
          await visible(ft_only, no_type), False)
    check("8h an employee with no employment type still gets an all-types policy",
          await visible(ordinary, no_type), True)
    check("8i an empty selection reaches nobody",
          await visible(dict(ordinary, employment_type_mode="selected",
                             applicable_employment_types=[]), confirmed), False)

    print("\n== 9. The admin eligible list matches the resolver ==")
    listed = await server._eligible_employees_for_policy("fx_ru_ft")
    active = await db.employees.find(
        {"id": {"$in": emp_ids}, "employee_status": {"$ne": "Inactive"}},
        {"_id": 0, "id": 1}).to_list(100)
    resolver = [e for e in active
                if await visible(ft_only, {"role": "employee", "employee_id": e["id"]})]
    check("9a the admin count equals the resolver's answer",
          sorted(e["id"] for e in listed if e["id"] in emp_ids),
          sorted(e["id"] for e in resolver))
    star_listed = await server._eligible_employees_for_policy(star_id)
    check("9b the admin Star Reward list is confirmed Full-time only",
          all(server._norm_employment_type(e.get("employment_type")) == "fulltime"
              and e.get("confirmation_date") for e in star_listed), True)
    draft = await server._eligible_employees_for_policy("fx_ordinary", override={
        "applicability_mode": "selected", "applicable_departments": ["fx-dept-ss"],
        "employment_type_mode": "all", "applicable_employment_types": []})
    check("9c a draft preview can be evaluated without saving it",
          [e["id"] for e in draft if e["id"] in emp_ids] == [outsider["employee_id"]], True)
    saved = await db.policies.find_one({"id": "fx_ordinary"}, {"_id": 0})
    check("9d the preview left the policy untouched",
          saved.get("applicability_mode") is None and saved.get("applicable_departments") is None,
          True)

    print("\n== 10. Saving an audience (admin endpoint) ==")
    hr = {"role": "hr", "id": "fx-admin"}
    await db.policies.update_one({"id": "fx_ordinary"}, {"$set": {
        "applicability_mode": "selected", "applicable_departments": ["fx-dept-ru"]}})
    await server.update_policy("fx_ordinary", {
        "employment_type_mode": "selected", "applicable_employment_types": ["Full-time"]}, hr)
    saved = await db.policies.find_one({"id": "fx_ordinary"}, {"_id": 0})
    check("10a an employment type saves without touching the saved departments",
          [saved.get("applicability_mode"), saved.get("applicable_departments"),
           saved.get("employment_type_mode"), saved.get("applicable_employment_types")],
          ["selected", ["fx-dept-ru"], "selected", ["Full-time"]])

    async def expect_400(label, policy_id, payload):
        from fastapi import HTTPException
        try:
            await server.update_policy(policy_id, payload, hr)
            check(label, "saved", "rejected")
        except HTTPException as exc:
            check(label, exc.status_code, 400)

    await expect_400("10b an empty employment type selection is rejected", "fx_ordinary",
                     {"employment_type_mode": "selected", "applicable_employment_types": []})
    await expect_400("10c an unknown employment type mode is rejected", "fx_ordinary",
                     {"employment_type_mode": "sometimes"})
    await expect_400("10d the Star Reward policy rejects a non Full-time selection", star_id,
                     {"employment_type_mode": "selected", "applicable_employment_types": ["Intern"]})
    await expect_400("10e the Star Reward policy rejects dropping the Research Unit", star_id,
                     {"applicability_mode": "selected", "applicable_departments": ["fx-dept-ss"]})
    await server.update_policy(star_id, {
        "employment_type_mode": "selected", "applicable_employment_types": ["Full-time"]}, hr)
    star_saved = await db.policies.find_one({"id": star_id}, {"_id": 0})
    check("10f a consistent Star Reward selection is accepted",
          star_saved.get("applicable_employment_types"), ["Full-time"])
    emp_user = {"role": "employee", "employee_id": confirmed["employee_id"]}
    try:
        await server.update_policy("fx_ordinary", {"employment_type_mode": "all"}, emp_user)
        check("10g an employee cannot change an audience", "saved", "rejected")
    except Exception as exc:
        check("10g an employee cannot change an audience", getattr(exc, "status_code", None), 403)

    await db.policies.delete_many({"id": {"$in": ["fx_ordinary", "fx_ru", "fx_support",
                                                 "fx_ru_ft", star_id]}})

    await db.employees.delete_many({"id": {"$in": emp_ids}})
    check("7a fixtures removed",
          await db.employees.count_documents({"id": {"$in": emp_ids}}), 0)

    print(f"\n{'ALL PASS' if not FAILED else 'FAILURES: ' + str(FAILED)} ({PASSED} checks)")
    return 0 if not FAILED else 1


sys.exit(asyncio.run(main()))
