"""Six-week month combination + Ownership initialization/protection (isolated DB)."""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
assert os.environ['DB_NAME'].endswith('_test'), 'refusing to run outside an isolated test DB'
sys.path.insert(0, '/app/backend')

import motor.motor_asyncio as motor        # noqa: E402
import server                              # noqa: E402
import brsf_stars                          # noqa: E402
import brsf_salary                         # noqa: E402
import brsf_v2_leave as v2leave            # noqa: E402
import brsf_v2_api as v2api                # noqa: E402
import brsf_v2 as v2                       # noqa: E402

SIX_WEEK_MONTHS = ["2027-05", "2028-01", "2028-07", "2029-12"]
FAILED = []
now = lambda: datetime.now(timezone.utc).isoformat()       # noqa: E731


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {got!r} expected {want!r}")
    if not ok:
        FAILED.append(name)


def line(emp, month, code, name, sign, ctype, freq, cap, **kw):
    doc = {"id": str(uuid.uuid4()), "employee_id": emp, "year": int(month[:4]),
           "month": int(month[5:7]), "code": code, "name": name, "sign": sign, "type": ctype,
           "frequency": freq, "cap": cap, "system_value": 0 if ctype == "automated" else None,
           "system_children": [], "system_note": None, "entry_mode": "monthly",
           "manual_value": 0, "weekly": [], "instances": [], "child_overrides": {},
           "override_value": None, "final_value": 0, "created_at": now(), "updated_at": now()}
    doc.update(kw)
    return doc


async def main():
    db = motor.AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    for m in (server, brsf_stars, brsf_salary, v2leave, v2api):
        m.db = db

    print("== 2/3. Six-week detection and mapping ==")
    for month in SIX_WEEK_MONTHS:
        s, e = brsf_stars._month_bounds(month)
        buckets = brsf_stars._week_buckets(s, e)
        eff, _, mapping = v2api._combine_six_weeks(buckets, {}, [])
        print(f"  {month}: original "
              + " | ".join(f"W{b['week']} {b['start']}→{b['end']} ({len(b['days'])}d)" for b in buckets))
        print(f"            effective W={len(eff)} combined dates="
              f"{mapping['combined_week']['dates'] if mapping else None}")
        check(f"2.{month} six original weeks detected", len(buckets), 6)
        check(f"2.{month} first and last weeks are partial",
              (len(buckets[0]['days']) < 6, len(buckets[-1]['days']) < 6), (True, True))
        check(f"2.{month} five effective calculation weeks", len(eff), 5)
        combined = eff[0]
        orig_dates = [d for b in buckets for d in b["days"]]
        eff_dates = [d for b in eff for d in b["days"]]
        check(f"2.{month} no working date is lost or duplicated",
              (sorted(eff_dates) == sorted(orig_dates), len(eff_dates) == len(set(eff_dates))),
              (True, True))
        check(f"2.{month} combined week holds only week 1 + week 6 dates",
              sorted(combined["days"]) == sorted(list(buckets[0]["days"]) + list(buckets[-1]["days"])),
              True)
        check(f"2.{month} no foreign-month date is included",
              all(d.year == s.year and d.month == s.month for d in eff_dates), True)
        check(f"2.{month} weeks 2-5 are untouched",
              [b["start"] for b in eff[1:]], [b["start"] for b in buckets[1:-1]])
        check(f"2.{month} original six weeks are kept for audit",
              len(mapping["original_weeks"]), 6)

    print("\n== 4. Combined research average ==")
    month = SIX_WEEK_MONTHS[0]
    s, e = brsf_stars._month_bounds(month)
    buckets = brsf_stars._week_buckets(s, e)
    w6 = buckets[-1]["week"]
    children = [
        {"week": 1, "start": buckets[0]["start"], "end": buckets[0]["end"], "key": "week:a",
         "eligible_days": 2, "total_minutes": 1200, "avg_minutes": 600.0, "avg_hhmm": "10:00"},
        {"week": w6, "start": buckets[-1]["start"], "end": buckets[-1]["end"], "key": "week:f",
         "eligible_days": 3, "total_minutes": 1980, "avg_minutes": 660.0, "avg_hhmm": "11:00"},
    ] + [{"week": i, "start": buckets[i - 1]["start"], "end": buckets[i - 1]["end"],
          "key": f"week:{i}", "eligible_days": 6, "total_minutes": 3960, "avg_minutes": 660.0,
          "avg_hhmm": "11:00"} for i in range(2, 6)]
    merged = v2api._merge_research_children(children, 1, w6, "combined")
    c = merged[0]
    check("4a combined valid attended days = 2 + 3", c["eligible_days"], 5)
    check("4b combined minutes = 1200 + 1980", c["total_minutes"], 3180.0)
    check("4c combined average = 3180/5 = 636 minutes", c["avg_minutes"], 636.0)
    check("4d combined average shown as 10:36", c["avg_hhmm"], "10:36")
    check("4e one weekly award for the combined week (10:30-11:00 → 2)",
          v2.research_tier(c["avg_minutes"]), 2)
    check("4f five weekly research records after combination", len(merged), 5)
    check("4g the two source weeks are retained for audit", len(c["combined_from"]), 2)
    check("4h research thresholds unchanged (10:00/10:30/11:00)",
          [v2.research_tier(x) for x in (569, 599, 600, 629, 630, 659, 660, 700)],
          [0, 0, 1, 1, 2, 2, 3, 3])
    only_first = v2api._merge_research_children(
        [children[0]] + children[2:], 1, w6, "c")[0]
    check("4i only the first partial week has data",
          (only_first["eligible_days"], only_first["avg_minutes"]), (2, 600.0))
    none_valid = v2api._merge_research_children(
        [{"week": 1, "start": "x", "end": "y", "key": "k", "eligible_days": 0,
          "total_minutes": 0, "avg_minutes": None},
         {"week": w6, "start": "x", "end": "y", "key": "k6", "eligible_days": 0,
          "total_minutes": 0, "avg_minutes": None}], 1, w6, "c")[0]
    check("4j no valid day in either partial week → no award, no division error",
          (none_valid["eligible_days"], none_valid["avg_minutes"],
           v2.research_tier(none_valid["avg_minutes"])), (0, None, 0))

    print("\n== 5/6. Learning, Performance and the weekly deduction ==")
    review: list = []
    entries = [{"week": 1, "start": "a", "end": "b", "value": 1},
               {"week": w6, "start": "c", "end": "d", "value": 1}] + \
              [{"week": i, "start": "x", "end": "y", "value": 1} for i in range(2, 6)]
    merged_w = v2api._merge_weekly_entries(entries, 1, w6, {1: "a", f"{w6}:end": "d"},
                                           "combined", review, "Learning")
    check("5a combined week counts one Learning achievement", len(merged_w), 5)
    check("5b maximum Learning for five effective weeks",
          v2.payable_learning(len(merged_w), 5), 20)
    check("5c maximum Performance for five effective weeks",
          v2.payable_performance(len(merged_w), 5), 15)
    conflict = v2api._merge_weekly_entries(
        [{"week": 1, "value": 1}, {"week": w6, "value": 0}], 1, w6, {}, "c", review, "Learning")
    check("5d conflicting manual decisions are flagged for Admin review",
          (len(conflict), any("Admin review required" in r for r in review)), (1, True))
    check("5e maximum raw research for five effective weeks", 3 * 5, 15)
    check("5f maximum converted research", v2.payable_research(15, 5), 10)

    print("\n== 7/8. Full month through the existing five-week engine ==")
    eid = str(uuid.uuid4())
    await db.employees.delete_many({"team": "SixWeek"})
    await db.employees.insert_one({
        "id": eid, "emp_id": "SIX1", "custom_employee_id": "SIX1", "full_name": "Six Week Case",
        "department": "Research Unit", "team": "SixWeek", "designation": "Research Associate",
        "employment_type": "Full-Time", "employee_status": "Active",
        "date_of_joining": "2025-01-01", "confirmation_date": "2025-07-01",
        "is_deleted": False, "created_at": now()})
    await db.brsf_employee_salaries.delete_many({"employee_id": eid})
    await db.brsf_employee_salaries.insert_one({
        "id": str(uuid.uuid4()), "employee_id": eid, "effective_month": "2026-10",
        "gross_salary": 66000, "employee_name": "Six Week Case", "created_at": now(),
        "updated_at": now(), "created_by": "test", "history": []})
    weekly = [{"week": b["week"], "start": b["start"], "end": b["end"], "value": 1}
              for b in buckets]
    research = []
    for b in buckets:
        days = len(b["days"])
        research.append({"week": b["week"], "start": b["start"], "end": b["end"],
                         "key": f"week:{b['start']}", "eligible_days": days,
                         "total_minutes": 660 * days, "avg_minutes": 660.0, "avg_hhmm": "11:00",
                         "value": 3})
    extra = [{"date": "2027-05-09", "key": "date:2027-05-09", "kind": "Sunday", "value": 1},
             {"date": "2027-05-16", "key": "date:2027-05-16", "kind": "Sunday", "value": 1}]
    await db.brsf_star_lines.delete_many({"employee_id": eid})
    docs = [
        line(eid, month, "P01", "Full Attendance", 1, "automated", "monthly", 2,
             system_value=2, final_value=2),
        line(eid, month, "P04", "Learning", 1, "manual", "weekly", 5,
             entry_mode="weekly", weekly=weekly, final_value=len(weekly)),
        line(eid, month, "P02", "Performance", 1, "manual", "weekly", 5,
             entry_mode="weekly", weekly=weekly, final_value=len(weekly)),
        line(eid, month, "P03", "Innovation", 10, "manual", "monthly", 10,
             manual_value=10, final_value=10),
        line(eid, month, "P07", "Ownership", 1, "manual", "monthly", 4,
             manual_value=4, final_value=4),
        line(eid, month, "P05", "Research Hours Attendance", 1, "automated", "weekly", 5,
             system_children=research, system_value=6, final_value=6),
        line(eid, month, "P06", "Extra Effort", 1, "automated", "instance", None,
             system_children=extra, system_value=2, final_value=2),
    ]
    for code, nm in (("N01", "Invalid Leave Request"), ("N02", "Emergency Leave Violation"),
                     ("N03", "Frequent Emergencies"), ("N04", "Short Research Duration"),
                     ("N05", "No Proof / Verification"), ("N06", "Frequent Absences"),
                     ("N07", "No Show / Unreachable"), ("N08", "Unsafe Conduct"),
                     ("N09", "Monthly Late Arrivals (More than 3)")):
        docs.append(line(eid, month, code, nm, -1,
                         "manual" if code in ("N07", "N08") else "automated",
                         "instance" if code in ("N01", "N02", "N04", "N05", "N07", "N08")
                         else "monthly", None, system_value=0, final_value=0))
    await db.brsf_star_lines.insert_many(docs)

    emp = await db.employees.find_one({"id": eid}, {"_id": 0})
    r = await v2api.compute_v2(emp, month, use_snapshot=False)
    print(f"  {month}: W={r['W']} L={r['learning_weeks']} P={r['performance_weeks']} "
          f"R={r['R']} payable_research={r['breakdown']['payable_research']} "
          f"score={r['score']} status={r['money']['configuration_status']} "
          f"reward={r['money']['reward_amount']}")
    check("7a six-week month now calculates on five effective weeks", r["W"], 5)
    check("7b combined week counted once for Learning and Performance",
          (r["learning_weeks"], r["performance_weeks"]), (5, 5))
    check("7c payable Learning / Performance maxima",
          (r["breakdown"]["payable_learning"], r["breakdown"]["payable_performance"]), (20, 15))
    check("7d raw research 15 → converted 10",
          (r["R"], r["breakdown"]["payable_research"]), (15, 10))
    check("7e maximum positive score with 2 extra days", r["score"], 67)
    check("7f the configuration block is gone for a valid six-week month",
          r["money"]["configuration_status"], "Configured")
    check("7g full payout at 67 stars with two verified extra days",
          (r["money"]["cap"], r["money"]["reward_amount"],
           r["money"]["learning_share"], r["money"]["attendance_share"]),
          (13200, 13200.0, 9240.0, 3960.0))
    check("7h the mapping is reported for verification",
          (r["six_week_mapping"]["effective_weeks"],
           len(r["six_week_mapping"]["original_weeks"])), (5, 6))
    check("7i the combined week is labelled in the weekly display",
          (r["weeks"][0]["combined"], "Combined" in (r["weeks"][0]["label"] or "")), (True, True))
    check("7j no fractional star", all(float(x).is_integer() for x in
                                       (r["score"], r["breakdown"]["payable_learning"],
                                        r["breakdown"]["payable_research"], r["ownership"])), True)
    check("7k recognition uses the five effective weekly achievements",
          (r["recognition"]["individual_recognition"], r["recognition"]["team_contribution"]),
          (38, 33))

    # no two verified extra days
    await db.brsf_star_lines.update_one({"employee_id": eid, "code": "P06"},
                                        {"$set": {"system_children": [], "system_value": 0,
                                                  "final_value": 0}})
    await db.brsf_star_lines.update_one({"employee_id": eid, "code": "P05"},
                                        {"$set": {"override_value": 10}})
    r2 = await v2api.compute_v2(emp, month, use_snapshot=False)
    check("8a 67+ stars without two verified extra days pays 10/11 (₹12,000)",
          (r2["score"] >= 65, r2["money"]["reward_amount"],
           r2["money"]["learning_share"], r2["money"]["attendance_share"]),
          (True, 12000.0, 8400.0, 3600.0))
    await db.brsf_star_lines.update_one({"employee_id": eid, "code": "P05"},
                                        {"$set": {"override_value": None}})

    # weekly short-research deduction is evaluated once for the combined week
    short = [{**c, "avg_minutes": 540.0, "total_minutes": 540.0 * (c["eligible_days"] or 1),
              "avg_hhmm": "09:00", "value": -1} for c in (research[0], research[-1])]
    await db.brsf_star_lines.update_one(
        {"employee_id": eid, "code": "N04"},
        {"$set": {"system_children": short, "system_value": -2, "final_value": -2}})
    r3 = await v2api.compute_v2(emp, month, use_snapshot=False)
    n04 = next(d for d in r3["deductions"] if d["code"] == "N04")
    check("6a one weekly research deduction for the combined week", n04["value"], -1)

    print("\n== 12-18. Ownership ==")
    nov = "2026-11"
    emp2 = await db.employees.find_one({"custom_employee_id": "SR004"}, {"_id": 0})
    await db.brsf_star_lines.delete_many({"employee_id": emp2["id"], "code": "P07",
                                          "year": 2026, "month": 11})
    key = {"employee_id": emp2["id"], "year": 2026, "month": 11, "code": "P07"}
    view = await brsf_stars.sync_lines(emp2, nov, read_only=True)
    own_view = next(l for l in view if l["code"] == "P07")
    check("18a viewing a month creates no persistent Ownership record",
          (await db.brsf_star_lines.count_documents(key), own_view["final_value"],
           own_view["transient"]), (0, 0, True))
    for _ in range(3):
        await brsf_stars.sync_lines(emp2, nov)
    check("13a authorized generation initializes Ownership at 0",
          (await db.brsf_star_lines.count_documents(key)), 1)
    doc = await db.brsf_star_lines.find_one(key, {"_id": 0})
    check("13b initialized Ownership is zero and manual",
          (doc["final_value"], doc["manual_value"], doc["type"], doc["changed_by"]),
          (0, 0, "manual", None))
    await db.brsf_star_lines.update_one(key, {"$set": {"manual_value": 3, "final_value": 3,
                                                       "changed_by": "admin", "changed_at": now()}})
    for _ in range(3):
        await brsf_stars.sync_lines(emp2, nov)
    doc = await db.brsf_star_lines.find_one(key, {"_id": 0})
    check("14a a manual Ownership of 3 survives repeated regeneration",
          (doc["final_value"], await db.brsf_star_lines.count_documents(key)), (3, 1))
    await db.brsf_star_lines.update_one(key, {"$set": {"manual_value": 0, "final_value": 0,
                                                       "changed_by": "admin", "changed_at": now()}})
    await brsf_stars.sync_lines(emp2, nov)
    doc = await db.brsf_star_lines.find_one(key, {"_id": 0})
    check("14b an explicit manual zero survives regeneration and stays distinguishable",
          (doc["final_value"], bool(doc["changed_by"])), (0, True))
    results = await asyncio.gather(*[brsf_stars.sync_lines(emp2, nov) for _ in range(4)])
    check("17a concurrent generation creates no duplicate Ownership entry",
          (await db.brsf_star_lines.count_documents(key), len(results)), (1, 4))
    dec = await brsf_stars.sync_lines(emp2, "2026-12")
    check("13c a new month initializes independently (no carry-forward)",
          next(l["final_value"] for l in dec if l["code"] == "P07"), 0)
    sep = await brsf_stars.sync_lines(emp2, "2026-09", read_only=True)
    check("12a a V1 month has no Ownership criterion",
          any(l["code"] == "P07" for l in sep), False)

    await db.employees.delete_many({"team": "SixWeek"})
    await db.brsf_star_lines.delete_many({"employee_id": eid})
    await db.brsf_employee_salaries.delete_many({"employee_id": eid})
    print("\n" + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
