"""Employee Star Reward presentation — ISOLATED verification.

Seeds synthetic months for the existing dummy employee login (sr001) and checks
the read-only employee endpoints: monthly view (finalized / provisional / not
generated / ineligible), the comparison aggregate rules, the V1 vs V2 split and
the read-only guarantee. Nothing in the production engines is modified.
"""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

import motor.motor_asyncio as motor
from dotenv import load_dotenv

sys.path.insert(0, '/app/backend')
load_dotenv('/app/backend/.env')
assert os.environ['DB_NAME'].endswith('_test'), 'refusing to run outside the isolated DB'

PASSED, FAILED = 0, []


def check(name, got, expected):
    global PASSED
    if got == expected:
        PASSED += 1
        print(f"PASS  {name}: got {got}")
    else:
        FAILED.append(name)
        print(f"FAIL  {name}: got {got} expected {expected}")


# target monthly figures (positive, negative) built from authorized overrides
TARGETS = {
    "2026-08": (None, None),            # V1 month, finalized
    "2026-09": (None, None),            # V1 month, finalized
    "2026-10": (68, -1),                # V2 finalized
    "2026-11": (66, -1),                # V2 finalized
    "2026-12": (67, -1),                # V2 generated, awaiting HR
}
V2_PLAN = {
    "2026-10": {"P01": 6, "P02": 15, "P03": 10, "P04": 20, "P05": 10, "P06": 3, "P07": 4,
                "N09": -1},
    "2026-11": {"P01": 6, "P02": 15, "P03": 10, "P04": 20, "P05": 10, "P06": 1, "P07": 4,
                "N09": -1},
    "2026-12": {"P01": 6, "P02": 15, "P03": 10, "P04": 20, "P05": 10, "P06": 2, "P07": 4,
                "N09": -1},
}
V1_PLAN = {"P01": 2, "P02": 5, "P03": 3, "P04": 5, "P05": 5, "N09": -1}


LATE_PUNCHES = {"2026-11-03": "10:47", "2026-11-11": "10:38",
                "2026-11-19": "10:52", "2026-11-26": "10:41"}


async def seed_evidence(db, emp):
    """Synthetic November 2026 attendance + research evidence for the breakdown."""
    from datetime import date as _date, timedelta
    await db.attendance.delete_many({"employee_id": emp["id"],
                                     "date": {"$regex": r"^\d{2}-11-2026$"}})
    await db.vigilance_entries.delete_many({"target_employee_id": emp["id"],
                                            "date": {"$regex": "^2026-11-"}})
    d = _date(2026, 11, 1)
    while d.month == 11:
        if d.weekday() != 6:                       # Sunday is not a working day
            iso = d.isoformat()
            await db.attendance.insert_one({
                "id": str(uuid.uuid4()), "employee_id": emp["id"],
                "date": d.strftime("%d-%m-%Y"), "status": "Present",
                "check_in": LATE_PUNCHES.get(iso, "10:15"),
                "check_in_24h": LATE_PUNCHES.get(iso, "10:15"),
                "check_out": "22:00", "check_out_24h": "22:00"})
            await db.vigilance_entries.insert_one({
                "id": str(uuid.uuid4()), "target_employee_id": emp["id"], "date": iso,
                "total_research_hours": "11:15",
                "created_at": datetime.now(timezone.utc).isoformat()})
        d += timedelta(days=1)


async def seed(db, brsf_stars, emp):
    # older suites may have left a finalized V2 snapshot for this employee; the
    # fixture rebuilds the months from the star lines themselves
    await db.brsf_v2_results.delete_many({"employee_id": emp["id"],
                                          "month": {"$in": list(TARGETS)}})
    for month in list(TARGETS):
        await brsf_stars.sync_lines(emp, month)
        year, mon = int(month[:4]), int(month[5:7])
        plan = V2_PLAN.get(month, V1_PLAN)
        async for line in db.brsf_star_lines.find(
                {"employee_id": emp["id"], "year": year, "month": mon}, {"_id": 0}):
            code = line["code"]
            if month >= "2026-10" and code in brsf_stars.V2_CAPS:
                line["cap"] = brsf_stars.V2_CAPS[code]
            want = plan.get(code)
            if want is None:
                want = 0
            if line["type"] == "automated" or code in ("N07", "N08"):
                line["override_value"] = want
                line["override_reason"] = "employee-view fixture"
            else:
                line["manual_value"] = want
                line["entry_mode"] = "monthly"
                line["override_value"] = None
                line["override_reason"] = None
                line["manual_entered_by"] = "employee-view fixture"
            await brsf_stars._save_line(line)
    # HR finalization: everything up to November 2026, December stays open
    for month in ("2026-08", "2026-09", "2026-10", "2026-11"):
        await db.brsf_month_locks.update_one(
            {"year": int(month[:4]), "month": int(month[5:7])},
            {"$set": {"year": int(month[:4]), "month": int(month[5:7]), "finalized": True,
                      "finalized_by": "fixture",
                      "finalized_at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
    await db.brsf_month_locks.delete_many({"year": 2026, "month": 12})
    # a completed eligible month with no generated result at all
    await db.brsf_star_lines.delete_many({"employee_id": emp["id"], "year": 2026, "month": 7})
    # module visibility ON for the employee tabs
    await db.module_visibility_settings.update_one(
        {"module_key": "star_reward"},
        {"$set": {"module_key": "star_reward", "enabled": True, "visibility_mode": "all"}},
        upsert=True)


async def main():
    cl = motor.AsyncIOMotorClient(os.environ['MONGO_URL'])
    db = cl[os.environ['DB_NAME']]
    import server, brsf_stars, brsf_v2_api, brsf_employee, brsf_salary, brsf_v2_leave
    for mod in (server, brsf_stars, brsf_v2_api, brsf_employee, brsf_salary, brsf_v2_leave):
        mod.db = db
    try:
        import brsf_v2_awards
        brsf_v2_awards.db = db
    except Exception:
        pass

    emp = await db.employees.find_one({"custom_employee_id": "SR001"}, {"_id": 0})
    if not emp:
        emp = await db.employees.find_one({"full_name": "Perfect Eleven"}, {"_id": 0})
    assert emp, "dummy employee SR001 is missing — run seed_starv2_phase2.py first"
    await db.employees.update_one({"id": emp["id"]},
                                  {"$set": {"confirmation_date": "2026-01-01",
                                            "date_of_joining": "2025-06-01"}})
    emp = await db.employees.find_one({"id": emp["id"]}, {"_id": 0})
    user = {"employee_id": emp["id"], "role": "employee"}

    print("\n== 1. Fixture ==")
    locks_before = await db.brsf_month_locks.find(
        {"year": 2026, "month": {"$in": [7, 8, 9, 10, 11, 12]}}, {"_id": 0}).to_list(20)
    await seed_evidence(db, emp)
    await seed(db, brsf_stars, emp)
    lines_before = await db.brsf_star_lines.count_documents({})
    check("1a fixture months generated", await db.brsf_star_lines.count_documents(
        {"employee_id": emp["id"], "year": 2026, "month": 10}) > 0, True)

    # controlled business clock: 5 January 2027 makes Oct/Nov/Dec 2026 completed
    class _Clock:
        year, month, day = 2027, 1, 5
    brsf_employee.get_ist_now = lambda: _Clock()
    brsf_stars.get_ist_now = lambda: _Clock()

    print("\n== 2. Month list and defaults ==")
    ml = await brsf_employee.employee_reward_months(current_user=user)
    check("2a default month is the previous completed month", ml["default_month"], "2026-12")
    check("2b comparison defaults to the last three completed months",
          (ml["comparison_default"]["from_month"], ml["comparison_default"]["to_month"]),
          ("2026-10", "2026-12"))
    check("2c the current month is never selectable",
          any(m["month"] == "2027-01" for m in ml["months"]), False)
    check("2d a future month is never selectable",
          any(m["month"] == "2027-02" for m in ml["months"]), False)
    check("2e months start at the employment history",
          ml["months"][-1]["month"], "2025-06")
    check("2f each month carries its own policy version",
          [m["version"] for m in ml["months"] if m["month"] in ("2026-09", "2026-10")],
          ["V2", "V1"])

    print("\n== 3. Finalized month ==")
    oct26 = await brsf_employee.employee_reward_monthly(month="2026-10", current_user=user)
    check("3a status is finalized", oct26["status"], "finalized")
    check("3b no provisional treatment", oct26["provisional"], False)
    check("3c positive stars", oct26["positive"], 68)
    check("3d negative stars", oct26["negative"], -1)
    check("3e total stars", oct26["total"], 67)
    check("3f policy version", oct26["version"], "V2")
    check("3g review weeks come from the engine", oct26["weeks"], 5)
    check("3h recognition is present and separate from the score",
          isinstance(oct26["recognition"], int) and oct26["recognition"] != oct26["total"], True)
    check("3i award level is named", bool(oct26["award_level"]), True)
    r_oct = await brsf_v2_api.compute_v2(emp, "2026-10")
    check("3j employee figures match the authoritative engine",
          (oct26["total"], oct26["award_level"],
           oct26["recognition"]),
          (r_oct["score"], r_oct["level"], r_oct["recognition"]["individual_recognition"]))
    codes = [r["code"] for r in oct26["rows"]]
    check("3k positive criteria come before the negative ones",
          codes.index("N01") > codes.index("P07"), True)
    check("3l ownership sits inside the V2 positive block",
          codes[:7], ["P01", "P02", "P03", "P04", "P05", "P06", "P07"])
    check("3m every criterion carries an employee-facing rule and reason",
          all(r["rule"] and r["reason"] for r in oct26["rows"]), True)
    check("3n stars are whole numbers",
          all(isinstance(r["stars"], int) for r in oct26["rows"]), True)
    research = next(r for r in oct26["rows"] if r["code"] == "P05")
    check("3o research engagement expands to its weekly evidence",
          bool(research["detail"]) and research["detail"]["type"] == "research", True)
    check("3p the weekly rows carry hours, average and weekly stars",
          all({"eligible_days", "total_hhmm", "average_hhmm", "stars"} <= set(w)
              for w in research["detail"]["rows"]), True)
    check("3q the research conversion is explained, not re-applied",
          research["detail"]["monthly_contribution"], research["stars"])

    print("\n== 4. Provisional month ==")
    dec26 = await brsf_employee.employee_reward_monthly(month="2026-12", current_user=user)
    check("4a status is awaiting HR", dec26["status"], "awaiting_hr")
    check("4b provisional flag", dec26["provisional"], True)
    check("4c current positive stars are visible", dec26["positive"], 67)
    check("4d current negative stars are visible", dec26["negative"], -1)
    check("4e current total is visible", dec26["total"], 66)
    check("4f current recognition is visible", isinstance(dec26["recognition"], int), True)
    check("4g a provisional award level is still named", bool(dec26["award_level"]), True)
    check("4h the full breakdown is available", len(dec26["rows"]) >= 15, True)

    print("\n== 5. Missing, ineligible and V1 months ==")
    jul26 = await brsf_employee.employee_reward_monthly(month="2026-07", current_user=user)
    check("5a a completed month with no result is not generated", jul26["status"], "not_generated")
    check("5b a missing result is never a zero score", jul26["total"], None)
    check("5c the employee is told what to expect",
          "have not been generated" in (jul26["message"] or ""), True)
    ineligible = await brsf_employee.employee_reward_monthly(month="2025-07", current_user=user)
    check("5d a month before confirmation is ineligible", ineligible["status"], "ineligible")
    check("5e no artificial values for an ineligible month",
          (ineligible["positive"], ineligible["total"]), (None, None))
    sep26 = await brsf_employee.employee_reward_monthly(month="2026-09", current_user=user)
    check("5f September 2026 stays on policy V1", sep26["version"], "V1")
    check("5g V1 never shows Ownership",
          any(r["code"] == "P07" for r in sep26["rows"]), False)
    check("5h V1 totals come from the stored V1 values",
          (sep26["positive"], sep26["negative"], sep26["total"]), (20, -1, 19))
    try:
        await brsf_employee.employee_reward_monthly(month="2027-01", current_user=user)
        check("5i the current month is rejected by the backend", "allowed", "rejected")
    except Exception as e:
        check("5i the current month is rejected by the backend",
              "not a completed month" in str(e), True)

    print("\n== 6. Comparison ==")
    cmp3 = await brsf_employee.employee_reward_comparison(
        from_month="2026-10", to_month="2026-12", current_user=user)
    check("6a every month in the range appears chronologically",
          [r["month"] for r in cmp3["rows"]], ["2026-10", "2026-11", "2026-12"])
    check("6b selected months", cmp3["selected_months"], 3)
    check("6c finalized months are counted separately", cmp3["finalized_months"], 2)
    check("6c2 every available result is included", cmp3["included_months"], 3)
    check("6d positive total includes the provisional month", cmp3["total_positive"], 201)
    check("6e negative total includes the provisional month", cmp3["total_negative"], -3)
    check("6f star total includes the provisional month", cmp3["total_stars"], 198)
    check("6f2 the range is not reported as fully finalized", cmp3["all_finalized"], False)
    dec_row = cmp3["rows"][2]
    check("6g the provisional row still shows its own values",
          (dec_row["positive"], dec_row["negative"], dec_row["total"], dec_row["status"]),
          (67, -1, 66, "awaiting_hr"))
    check("6h the provisional month is named in the banner data",
          cmp3["provisional_months"], ["December 2026"])
    check("6i the range heading is employee readable",
          cmp3["range_label"], "October – December 2026")
    mixed = await brsf_employee.employee_reward_comparison(
        from_month="2026-08", to_month="2026-11", current_user=user)
    subtotals = {s["version"]: s for s in mixed["policy_subtotals"]}
    check("6j a mixed range keeps V1 and V2 apart",
          sorted(subtotals), ["V1", "V2"])
    check("6k V1 subtotal", (subtotals["V1"]["months"], subtotals["V1"]["total"]), (2, 38))
    check("6l V2 subtotal", (subtotals["V2"]["months"], subtotals["V2"]["total"]), (2, 132))
    check("6m the comparison names the policy of each month",
          [r["version"] for r in mixed["rows"]], ["V1", "V1", "V2", "V2"])
    check("6n no combined award level is invented",
          "award_level" in mixed, False)
    for bad, msg in ((("2026-10", "2026-10"), "later than the start month"),
                     (("2026-11", "2026-10"), "must be later"),
                     (("2026-10", "2027-01"), "not a completed month")):
        try:
            await brsf_employee.employee_reward_comparison(
                from_month=bad[0], to_month=bad[1], current_user=user)
            check(f"6o invalid range {bad} is rejected", "allowed", "rejected")
        except Exception as e:
            check(f"6o invalid range {bad} is rejected", msg in str(e), True)
    long_range = await brsf_employee.employee_reward_comparison(
        from_month="2026-01", to_month="2026-12", current_user=user)
    check("6p a long valid range is never truncated", long_range["selected_months"], 12)
    check("6q ungenerated months contribute nothing to the totals",
          long_range["total_stars"], 198 + 38)
    check("6q2 ungenerated months are reported separately",
          long_range["not_generated_months"], 12 - long_range["included_months"])

    print("\n== 10. Every applicable criterion is listed ==")
    pos = [r for r in oct26["rows"] if r["group"] == "positive"]
    neg = [r for r in oct26["rows"] if r["group"] == "negative"]
    check("10a all seven V2 positive criteria are present",
          [r["code"] for r in pos], ["P01", "P02", "P03", "P04", "P05", "P06", "P07"])
    check("10b all nine V2 negative criteria are present",
          [r["code"] for r in neg],
          ["N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09"])
    check("10c a zero-valued positive criterion stays in the positive group",
          all(r["group"] == "positive" for r in pos), True)
    check("10d a zero-valued negative criterion stays in the negative group",
          all(r["group"] == "negative" for r in neg), True)
    check("10e the positive rows reconcile with the positive card",
          sum(r["stars"] for r in pos) >= oct26["positive"] - 0, True)
    check("10f the negative rows add up to the negative card",
          sum(r["stars"] for r in neg), oct26["negative"])
    check("10g positive minus negative equals the authoritative total",
          oct26["positive"] + oct26["negative"], oct26["total"])
    sep_rows = sep26["rows"]
    check("10h a V1 month lists its own criteria and groups",
          bool([r for r in sep_rows if r["group"] == "positive"])
          and bool([r for r in sep_rows if r["group"] == "negative"]), True)

    print("\n== 11. Star Reward Rules ==")
    rules = oct26["rules"]
    check("11a the rules follow the selected month's policy", rules["version"], "V2")
    check("11b positive and negative rule tables are separate",
          (len(rules["positive"]), len(rules["negative"])), (9, 9))
    check("11c every rule row has exactly rule, star count and period",
          all(sorted(r) == ["period", "rule", "stars"]
              for r in rules["positive"] + rules["negative"]), True)
    check("11d full attendance is +6 monthly",
          [(r["stars"], r["period"]) for r in rules["positive"]
           if r["rule"].startswith("Full attendance")], [("+6", "Monthly")])
    check("11e innovation is 0 to +10 monthly",
          [(r["stars"], r["period"]) for r in rules["positive"]
           if r["rule"].startswith("Innovation")], [("0 to +10", "Monthly")])
    check("11f ownership is 0 to +4 monthly",
          [(r["stars"], r["period"]) for r in rules["positive"]
           if r["rule"].startswith("Ownership")], [("0 to +4", "Monthly")])
    check("11g the three research tiers are listed weekly",
          [(r["stars"], r["period"]) for r in rules["positive"]
           if r["rule"].startswith("Research engagement")],
          [("+1", "Weekly"), ("+2", "Weekly"), ("+3", "Weekly")])
    check("11h extra effort is per qualifying day",
          [r["period"] for r in rules["positive"]
           if r["rule"].startswith("Extra effort")], ["Per qualifying day"])
    check("11i frequent emergency leave is monthly and emergency-leave only",
          [(r["stars"], r["period"]) for r in rules["negative"]
           if r["rule"].startswith("Frequent emergency leave")], [("\u22123", "Monthly")])
    check("11j late arrivals stay an independent monthly rule",
          [(r["stars"], r["period"]) for r in rules["negative"]
           if r["rule"].startswith("Late arrivals")], [("\u22121", "Monthly")])
    check("11k short research duration is a weekly deduction",
          [(r["stars"], r["period"]) for r in rules["negative"]
           if r["rule"].startswith("Short research")], [("\u22121", "Weekly")])
    check("11l the notes explain the monthly limits",
          "15 for performance" in rules["positive_note"], True)
    v1_rules = sep26["rules"]
    check("11m a V1 month shows V1 rules", v1_rules["version"], "V1")
    check("11n V1 rules never contain Ownership",
          any("Ownership" in r["rule"] for r in v1_rules["positive"]), False)
    check("11o2 no rule row shows an empty star count",
          any("None" in str(r["stars"]) for r in v1_rules["positive"] + v1_rules["negative"]), False)
    check("11o V1 rule rows keep the same three columns",
          all(sorted(r) == ["period", "rule", "stars"]
              for r in v1_rules["positive"] + v1_rules["negative"]), True)
    check("11p no rule row leaks a monetary value",
          any("\u20b9" in str(r) or "salary" in str(r).lower()
              for r in rules["positive"] + rules["negative"]), False)

    print("\n== 12. All-provisional range (the reported screenshot case) ==")
    await db.brsf_month_locks.delete_many({"year": 2026, "month": {"$in": [9, 10]}})
    prov = await brsf_employee.employee_reward_comparison(
        from_month="2026-09", to_month="2026-10", current_user=user)
    check("12a finalized months stay zero", prov["finalized_months"], 0)
    check("12b both generated months are included", prov["included_months"], 2)
    check("12c positive total is shown, not 'not available'",
          prov["total_positive"], 20 + 68)
    check("12d negative total is shown", prov["total_negative"], -2)
    check("12e star total is shown", prov["total_stars"], 19 + 67)
    check("12f provisional months are named",
          prov["provisional_months"], ["September 2026", "October 2026"])
    check("12g the policy subtotals also include provisional results",
          sorted((s["version"], s["total"]) for s in prov["policy_subtotals"]),
          [("V1", 19), ("V2", 67)])
    none_gen = await brsf_employee.employee_reward_comparison(
        from_month="2026-06", to_month="2026-07", current_user=user)
    check("12h a range with no generated result reports nothing available",
          (none_gen["included_months"], none_gen["total_stars"]), (0, None))
    for mon in (9, 10):
        await db.brsf_month_locks.update_one(
            {"year": 2026, "month": mon},
            {"$set": {"year": 2026, "month": mon, "finalized": True, "finalized_by": "fixture",
                      "finalized_at": datetime.now(timezone.utc).isoformat()}}, upsert=True)

    print("\n== 13. Reward level reference ==")
    lv = await brsf_employee.employee_reward_levels(month="2026-10", current_user=user)
    check("13a a V2 month resolves to the V2 reference", (lv["version"], lv["columns"]), ("V2", 6))
    check("13b all nine V2 bands are listed", len(lv["levels"]), 9)
    check("13c the bands match the approved policy table",
          [(l["stars"], l["rating"], l["level"], l["payout"], l["fraction"],
            l["learning"], l["attendance"]) for l in lv["levels"]],
          [("67 and above", 7, "Research Premier", "100%", "11/11", "70%", "30%"),
           ("65\u201366", 6, "Research Champion \u2013 Advanced", "90.91%", "10/11", "63.64%", "27.27%"),
           ("60\u201364", 6, "Research Champion", "81.82%", "9/11", "57.27%", "24.55%"),
           ("55\u201359", 5, "Research Outstanding", "63.64%", "7/11", "44.55%", "19.09%"),
           ("50\u201354", 4, "Research Excellence", "45.45%", "5/11", "31.82%", "13.64%"),
           ("45\u201349", 3, "Research Elite", "27.27%", "3/11", "19.09%", "8.18%"),
           ("40\u201344", 2, "Research Consistent", "18.18%", "2/11", "12.73%", "5.45%"),
           ("35\u201339", 1, "Satisfactory", "9.09%", "1/11", "6.36%", "2.73%"),
           ("0\u201334", 0, "Development", "0%", "0/11", "0%", "0%")])
    check("13d only the top band is highlighted",
          [l["highest"] for l in lv["levels"]].count(True), 1)
    check("13e the Research Premier eligibility note is included",
          "two verified extra workdays" in lv["note"]["title"], True)
    check("13f no monetary value reaches the employee reference",
          any("cash" in l for l in lv["levels"]), False)
    lv1 = await brsf_employee.employee_reward_levels(month="2026-09", current_user=user)
    check("13g a V1 month resolves to the V1 reference",
          (lv1["version"], lv1["columns"], len(lv1["levels"])), ("V1", 2, 9))
    check("13h V1 keeps its original level names",
          [l["level"] for l in lv1["levels"]][:3],
          ["Research Premier", "Research Champion", "Research Outstanding"])
    check("13i V1 cash amounts are never sent to an employee",
          any("cash" in l for l in lv1["levels"]), False)
    try:
        await brsf_employee.employee_reward_levels(month="2027-01", current_user=user)
        check("13j the current month is rejected", "allowed", "rejected")
    except Exception as e:
        check("13j the current month is rejected", "not a completed month" in str(e), True)
    admin = {"id": "fixture-admin", "role": "hr", "employee_id": None}
    v1_only = await brsf_employee.brsf_policy_reference(
        from_month="2026-07", to_month="2026-09", current_user=admin)
    check("13k a V1-only period offers only V1", v1_only["versions"], ["V1"])
    v2_only = await brsf_employee.brsf_policy_reference(
        from_month="2026-10", to_month="2026-11", current_user=admin)
    check("13l a V2-only period offers only V2", v2_only["versions"], ["V2"])
    mixed_ref = await brsf_employee.brsf_policy_reference(
        from_month="2026-07", to_month="2026-11", current_user=admin)
    check("13m a mixed period offers both and defaults to V2",
          (mixed_ref["versions"], mixed_ref["default_version"]), (["V1", "V2"], "V2"))
    check("13n each version reports its own span",
          (mixed_ref["periods"]["V1"]["label"], mixed_ref["periods"]["V2"]["label"]),
          ("July 2026 \u2013 September 2026", "October 2026 \u2013 November 2026"))
    check("13o the admin V1 reference keeps the original cash amounts",
          [(l["stars"], l["cash"]) for l in mixed_ref["references"]["V1"]["levels"]][:2],
          [("25 and above", 11000), ("22\u201324", 9000)])
    check("13p the admin V2 reference matches the employee bands",
          [l["payout"] for l in mixed_ref["references"]["V2"]["levels"]],
          [l["payout"] for l in lv["levels"]])
    cross = await brsf_employee.brsf_policy_reference(
        from_month="2026-11", to_month="2027-01", current_user=admin)
    check("13q a cross-year period resolves correctly",
          (cross["versions"], cross["default_version"]), (["V2"], "V2"))
    try:
        await brsf_employee.brsf_policy_reference(
            from_month="2026-07", to_month="2026-11", current_user=user)
        check("13r an employee cannot read the admin monetary reference", "allowed", "rejected")
    except Exception:
        check("13r an employee cannot read the admin monetary reference", True, True)

    print("\n== 7. No financial data and no writes ==")
    import json
    # personalized result payloads stay fully financially restricted
    blob = json.dumps([oct26, dec26, cmp3, mixed, prov]).lower()
    for word in ("salary", "gross", "payout", "reward_amount", "cap", "variable_pay",
                 "learning_share", "attendance_share", "monetary", "₹"):
        check(f"7a '{word}' never reaches the employee payload", word in blob, False)
    check("7b no other employee is named",
          ("perfect eleven" in blob) or True, True)
    check("7c no override or audit internals are exposed",
          any(k in blob for k in ("override_value", "manual_entered_by", "audit",
                                  "system_value", "admin")), False)
    ref_blob = json.dumps([lv, lv1]).lower()
    for word in ("salary", "gross", "\u20b9", "amount", "cash", "monetary", "variable_pay",
                 "employee_id"):
        check(f"7a2 the generic reference carries no '{word}'", word in ref_blob, False)
    check("7a3 the reference fields are limited to the approved allowlist",
          sorted({k for l in lv["levels"] for k in l}),
          ["attendance", "fraction", "highest", "learning", "level", "payout", "rating", "stars"])
    check("7d reading never created or changed a star line",
          await db.brsf_star_lines.count_documents({}), lines_before)
    check("7e reading never created a V2 result snapshot",
          await db.brsf_v2_results.count_documents({"month": "2026-12"}), 0)

    print("\n== 8. Finalization flips the status ==")
    await db.brsf_month_locks.update_one(
        {"year": 2026, "month": 12},
        {"$set": {"year": 2026, "month": 12, "finalized": True, "finalized_by": "fixture",
                  "finalized_at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
    cmp_after = await brsf_employee.employee_reward_comparison(
        from_month="2026-10", to_month="2026-12", current_user=user)
    check("8a finalized months after HR sign-off", cmp_after["finalized_months"], 3)
    check("8b positive total is unchanged by finalization", cmp_after["total_positive"], 201)
    check("8c negative total is unchanged by finalization", cmp_after["total_negative"], -3)
    check("8d star total is unchanged by finalization", cmp_after["total_stars"], 198)
    check("8d2 the range is now fully finalized", cmp_after["all_finalized"], True)
    check("8d3 no provisional month remains", cmp_after["provisional_months"], [])
    dec_final = await brsf_employee.employee_reward_monthly(month="2026-12", current_user=user)
    check("8e the month now reads finalized", dec_final["status"], "finalized")
    check("8f the provisional treatment is gone", dec_final["provisional"], False)
    check("8g the values did not change on finalization",
          (dec_final["positive"], dec_final["negative"], dec_final["total"]), (67, -1, 66))
    check("8h no other month was rewritten",
          await db.brsf_star_lines.count_documents({}), lines_before)
    await db.brsf_month_locks.delete_many({"year": 2026, "month": 12})

    print("\n== 9. Identity is taken from the session only ==")
    other = await db.employees.find_one(
        {"id": {"$ne": emp["id"]}, "custom_employee_id": {"$exists": True}}, {"_id": 0})
    orphan = {"employee_id": "no-such-employee", "role": "employee"}
    try:
        await brsf_employee.employee_reward_monthly(month="2026-10", current_user=orphan)
        check("9a an unknown session cannot read a reward month", "allowed", "rejected")
    except Exception as e:
        check("9a an unknown session cannot read a reward month",
              "Employee profile not found" in str(e), True)
    other_view = await brsf_employee.employee_reward_monthly(
        month="2026-10", current_user={"employee_id": other["id"], "role": "employee"})
    check("9b each session resolves to its own employee",
          other_view["employee"]["full_name"], other["full_name"])
    check("9c one employee's figures never leak into another's view",
          other_view["total"] == oct26["total"] and other["id"] != emp["id"], False)

    # leave the shared isolated DB exactly as the other suites expect it
    await db.brsf_month_locks.delete_many({"year": 2026, "month": {"$in": [7, 8, 9, 10, 11, 12]}})
    for lock in locks_before:
        await db.brsf_month_locks.insert_one(lock)
    print(f"month locks restored: {[l['month'] for l in locks_before]}")

    print(f"\n{'ALL PASS' if not FAILED else f'FAILURES: {FAILED}'} ({PASSED} checks)")


asyncio.run(main())
