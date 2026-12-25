"""Oct-2026 screenshot reproduction: V2 weekly research tiers, criteria order,
N03 combined frequency vs N09. Isolated dummy data only."""
import asyncio
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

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

FAILED = []
now = lambda: datetime.now(timezone.utc).isoformat()       # noqa: E731
MONTH = "2026-10"
# week 5 of the screenshot: 26-10 → 31-10, 6 eligible days, 82:25 total → 13:44 avg
WEEK_HOURS = {1: (1, 459), 2: (6, 3428), 3: (6, 3283), 4: (5, 2714), 5: (6, 4945)}


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {got!r} expected {want!r}")
    if not ok:
        FAILED.append(name)


async def main():
    db = motor.AsyncIOMotorClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
    for m in (server, brsf_stars, brsf_salary, v2leave, v2api):
        m.db = db

    print("== Issue 1: V2 weekly Research Engagement tiers ==")
    cases = [("00:00", 0, 0), ("07:39", 459, 0), ("09:03", 543, 0), ("09:07", 547, 0),
             ("09:29", 569, 0), ("09:30", 570, 0), ("09:31", 571, 0), ("09:59", 599, 0),
             ("10:00", 600, 1), ("10:01", 601, 1), ("10:29", 629, 1), ("10:30", 630, 2),
             ("10:31", 631, 2), ("10:59", 659, 2), ("11:00", 660, 3), ("11:01", 661, 3),
             ("12:00", 720, 3), ("13:44", 824, 3), ("15:00", 900, 3)]
    for label, minutes, tier in cases:
        check(f"1 tier for {label}", v2.research_tier(minutes), tier)
    check("1 precise boundary 10:29:50 is not the 10:30 tier",
          v2.research_tier(629.833), 1)
    check("1 precise boundary 629.999 stays tier 1", v2.research_tier(629.999), 1)
    check("1 V1 rule is untouched (single +1 at 10:00)",
          (brsf_stars.RESEARCH_POSITIVE_MIN, brsf_stars.RESEARCH_NEGATIVE_MAX), (600, 570))

    print("\n== Issue 1: October 2026 screenshot scenario end to end ==")
    eid = str(uuid.uuid4())
    await db.employees.delete_many({"team": "Screenshot"})
    await db.employees.insert_one({
        "id": eid, "emp_id": "SHOT1", "custom_employee_id": "SHOT1", "full_name": "Screenshot Case",
        "department": "Research Unit", "team": "Screenshot", "designation": "Research Associate",
        "employment_type": "Full-Time", "employee_status": "Active",
        "date_of_joining": "2025-01-01", "confirmation_date": "2025-07-01",
        "is_deleted": False, "created_at": now()})
    s, e = brsf_stars._month_bounds(MONTH)
    buckets = brsf_stars._week_buckets(s, e)
    research, n04 = [], []
    for b in buckets:
        days, total = WEEK_HOURS[b["week"]]
        avg = total / days
        research.append({"week": b["week"], "start": b["start"], "end": b["end"],
                         "key": f"week:{b['start']}", "eligible_days": days,
                         "total_minutes": total, "avg_minutes": round(avg, 2),
                         "avg_hhmm": brsf_stars._minutes_to_hhmm(avg),
                         "value": v2.research_tier(avg)})
        n04.append({"week": b["week"], "start": b["start"], "end": b["end"],
                    "key": f"week:{b['start']}", "eligible_days": days,
                    "avg_minutes": round(avg, 2), "value": -1 if avg < 570 else 0})
    lines = []
    for code, name, sign, ctype, freq, cap in brsf_stars.criteria_for_month(MONTH):
        doc = {"id": str(uuid.uuid4()), "employee_id": eid, "year": 2026, "month": 10,
               "code": code, "name": name, "sign": sign, "type": ctype, "frequency": freq,
               "cap": cap, "system_value": 0 if ctype == "automated" else None,
               "system_children": [], "system_note": None, "entry_mode": "monthly",
               "manual_value": 0, "weekly": [], "instances": [], "child_overrides": {},
               "override_value": None, "final_value": 0, "created_at": now(), "updated_at": now()}
        if code == "P05":
            doc.update({"system_children": research, "system_value": 3, "final_value": 3})
        if code == "N04":
            doc.update({"system_children": n04, "system_value": -3, "final_value": -3})
        lines.append(doc)
    await db.brsf_star_lines.delete_many({"employee_id": eid})
    await db.brsf_star_lines.insert_many(lines)

    emp = await db.employees.find_one({"id": eid}, {"_id": 0})
    r = await v2api.compute_v2(emp, MONTH, use_snapshot=False)
    weekly = [w for w in r["research_weekly"]]
    print("   weekly:", [(w["week"], w["avg_hhmm"], w["award"]) for w in weekly])
    check("6a week 5 average 13:44 awards +3", weekly[-1]["award"], 3)
    check("6b weeks 1-4 below 10:00 award 0", [w["award"] for w in weekly[:4]], [0, 0, 0, 0])
    check("6c monthly actual raw research stars", r["R"], 3)
    check("6d five-week month: normalized raw = actual", r["breakdown"]["N"], 3)
    check("6e converted payable research stars", r["breakdown"]["payable_research"], 3)
    n04_row = next(d for d in r["deductions"] if d["code"] == "N04")
    check("6f N04 short-research deduction stays separate", n04_row["value"], -3)
    check("6g the positive research star is not reduced by N04",
          (r["breakdown"]["payable_research"], r["deduction_total"]), (3, -3))

    print("\n== Issue 2: criteria order ==")
    order = [c[0] for c in brsf_stars.criteria_for_month(MONTH)]
    check("11a V2 order is positives then negatives",
          order, ["P01", "P02", "P03", "P04", "P05", "P06", "P07",
                  "N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09"])
    check("11b P07 sits immediately after P06 and before N01",
          (order[order.index("P07") - 1], order[order.index("P07") + 1]), ("P06", "N01"))
    v1_order = [c[0] for c in brsf_stars.criteria_for_month("2026-09")]
    check("11c V1 order and criteria set are unchanged",
          v1_order, ["P01", "P02", "P03", "P04", "P05", "P06",
                     "N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09"])
    synced = await brsf_stars.sync_lines(emp, MONTH, read_only=True)
    check("11d the served line order matches the policy order",
          [l["code"] for l in synced], order)

    print("\n== Issue 3: N03 emergency leave only vs N09 late arrivals ==")

    weekdays = [d for d in (date(2026, 10, 1) + timedelta(days=i) for i in range(31))
                if d.weekday() < 5]
    LEAVE_DAYS = weekdays[2:9]          # 05-Oct onwards
    LATE_DAYS = weekdays[9:21]          # 14-Oct onwards, never a leave date

    async def scenario(em_equiv: float, late_count: int):
        await db.leaves.delete_many({"employee_id": eid})
        await db.attendance.delete_many({"employee_id": eid})
        await db.late_requests.delete_many({"employee_id": eid})
        full, half = int(em_equiv), round(em_equiv - int(em_equiv), 2) >= 0.5
        for i in range(full + (1 if half else 0)):
            d, split = LEAVE_DAYS[i], ("First Half" if (half and i == full) else "Full Day")
            await db.leaves.insert_one({
                "id": str(uuid.uuid4()), "employee_id": eid, "leave_type": "Emergency Leave",
                "leave_split": split, "start_date": d.isoformat(), "end_date": d.isoformat(),
                "created_at": f"{d.isoformat()}T08:00:00", "reason": "family emergency",
                "supporting_document_url": "https://files/proof.pdf",
                "leave_validity": "Valid Leave", "status": "approved"})
        for i in range(late_count):
            d = LATE_DAYS[i]
            await db.attendance.insert_one({
                "id": str(uuid.uuid4()), "employee_id": eid, "date": d.strftime("%d-%m-%Y"),
                "check_in_24h": "10:45", "check_in": "10:45", "status": "Present"})
        sysv = await brsf_stars.compute_system_values(emp, MONTH)
        return sysv["N03"], sysv["N09"]

    # approved matrix: (emergency equivalent, qualifying late arrivals) -> (N03, N09)
    combos = [(0, 0, 0, 0), (0, 2, 0, 0), (0, 3, 0, 0), (0, 4, 0, -1), (0, 10, 0, -1),
              (1, 3, 0, 0), (1, 4, 0, -1), (2, 0, 0, 0), (2, 2, 0, 0), (2, 3, 0, 0),
              (2, 4, 0, -1), (2, 10, 0, -1), (2.5, 0, -3, 0), (2.5, 4, -3, -1),
              (3, 0, -3, 0), (3, 3, -3, 0), (3, 4, -3, -1), (5, 10, -3, -1)]
    for em, late, want_n03, want_n09 in combos:
        n03, n09 = await scenario(em, late)
        check(f"16 E={em} L={late} -> N03/N09", (n03["value"], n09["value"]),
              (want_n03, want_n09))
        check(f"16-flag E={em} L={late}: late arrivals never reach N03",
              [c for c in n03["children"] if c.get("source") == "late_entry"], [])

    check("16h 0.5 emergency day stays unpenalised", (await scenario(0.5, 0))[0]["value"], 0)
    check("16i 1.5 emergency days stay unpenalised", (await scenario(1.5, 0))[0]["value"], 0)
    check("16j 4 emergency days deduct exactly -3 once", (await scenario(4, 0))[0]["value"], -3)

    # screenshot scenario: 2 emergency days + 4 qualifying late arrivals
    n03, n09 = await scenario(2, 4)
    print("   N03 note:", n03["note"])
    check("17a screenshot scenario: N03 system star is 0", n03["value"], 0)
    check("17b screenshot scenario: N09 system star is -1", n09["value"], -1)
    check("17c the description shows emergency leave days only",
          n03["note"], "2 qualifying emergency leave day(s) this month. "
                       "More than 2 days deducts 3 stars.")
    for word in ("late", "combined", "occurrence"):
        check(f"17d the description never mentions '{word}'",
              word in n03["note"].lower(), False)
    check("17e expanded N03 details list the two emergency leave days only",
          [(c["date"], c["split"], c["equivalent"]) for c in n03["children"]],
          [(LEAVE_DAYS[0].isoformat(), "Full Day", 1.0),
           (LEAVE_DAYS[1].isoformat(), "Full Day", 1.0)])
    check("17f N09 expanded details still carry the four late dates",
          len([c for c in n09["children"] if c.get("counted")]), 4)
    check("17g N03 reports the emergency equivalent for the UI",
          n03["emergency_equivalent"], 2.0)

    await brsf_stars.sync_lines(emp, MONTH)
    r2 = await v2api.compute_v2(emp, MONTH, use_snapshot=False)
    d03 = next(d for d in r2["deductions"] if d["code"] == "N03")
    d09 = next(d for d in r2["deductions"] if d["code"] == "N09")
    check("24a the main screen and the V2 layer agree on N03/N09",
          (d03["value"], d09["value"]), (0, -1))
    check("24b no Unsafe Flag is raised by N03 at exactly 2 days",
          "N03" in r2["unsafe_flags"], False)
    check("24c the two criteria together deduct exactly 1 star",
          d03["value"] + d09["value"], -1)

    # above the threshold: exactly one -3 and one flag, no duplicates on regeneration
    await scenario(3, 4)
    await brsf_stars.sync_lines(emp, MONTH)
    await brsf_stars.sync_lines(emp, MONTH)
    r2b = await v2api.compute_v2(emp, MONTH, use_snapshot=False)
    check("25a 3 emergency days + 4 lates -> N03 -3 and N09 -1",
          (next(d["value"] for d in r2b["deductions"] if d["code"] == "N03"),
           next(d["value"] for d in r2b["deductions"] if d["code"] == "N09")), (-3, -1))
    check("25b repeated generation raises exactly one N03 Unsafe Flag",
          r2b["unsafe_flags"].count("N03"), 1)
    n03_rows = await db.brsf_star_lines.count_documents(
        {"employee_id": eid, "code": "N03", "year": 2026, "month": 10})
    check("25c repeated generation never duplicates the N03 line", n03_rows, 1)

    check("26a V2 renames N03 to Frequent Emergency Leave",
          next(c[1] for c in brsf_stars.criteria_for_month(MONTH) if c[0] == "N03"),
          "Frequent Emergency Leave")
    check("26b V1 keeps the original N03 name",
          next(c[1] for c in brsf_stars.criteria_for_month("2026-09") if c[0] == "N03"),
          "Frequent Emergencies")
    sep = await brsf_stars.compute_system_values(emp, "2026-09")
    check("31a V1 N03 keeps the emergency-equivalent rule and wording",
          "equivalent" in (sep["N03"].get("note") or ""), True)
    check("31b V1 N03 counts emergency leave only",
          [c for c in sep["N03"]["children"] if c.get("source") == "late_entry"], [])

    # manual waiver protection
    await brsf_stars.sync_lines(emp, MONTH)
    n03_line = await db.brsf_star_lines.find_one({"employee_id": eid, "code": "N03",
                                                  "year": 2026, "month": 10}, {"_id": 0})
    await db.brsf_star_lines.update_one({"id": n03_line["id"]},
                                        {"$set": {"override_value": 0, "final_value": 0}})
    await brsf_stars.sync_lines(emp, MONTH)
    n03_line = await db.brsf_star_lines.find_one({"id": n03_line["id"]}, {"_id": 0})
    check("21a an N03 waiver survives regeneration and keeps the system value",
          (n03_line["override_value"], n03_line["system_value"], n03_line["final_value"]),
          (0, -3, 0))
    r3 = await v2api.compute_v2(emp, MONTH, use_snapshot=False)
    check("21b the waiver is honoured by the V2 layer",
          next(d["value"] for d in r3["deductions"] if d["code"] == "N03"), 0)

    await db.employees.delete_many({"team": "Screenshot"})
    for c in ("brsf_star_lines", "leaves", "attendance", "late_requests"):
        await db[c].delete_many({"employee_id": eid})
    print("\n" + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
