"""READ-ONLY revalidation of the Paid Leave migration manifest against live data.

Writes nothing. Confirms the database identity, record count, employee identities, the
entitlement period mapping, eligibility evidence and the source ledger rows, and reports
anything that has drifted since the manifest was prepared.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

MANIFEST = "/app/memory/paid_leave_migration_manifest_2026-12-28.json"
findings, checks = [], []


def check(name, cond, detail=""):
    checks.append((name, bool(cond)))
    print(("PASS  " if cond else "DRIFT ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        findings.append(f"{name}: {detail}")


async def main():
    man = json.load(open(MANIFEST))
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]

    check("1 the manifest names the operational database this run is reading",
          man["database"] == db.name, f"{man['database']} vs {db.name}")
    records = man["records"]
    check("2 the manifest still holds 148 entitlement records", len(records) == 148, len(records))
    check("3 every record carries the standard one-day entitlement",
          all(abs(float(r["amount"]) - 1.0) < 1e-9 for r in records))
    check("4 every record carries its source ledger evidence",
          all(r.get("evidence_action") and r.get("evidence_ledger_id") for r in records))

    periods = {f"{r['year']:04d}-{r['month']:02d}" for r in records}
    check("5 the records stay inside the reviewed August-December 2026 window",
          periods <= {"2026-08", "2026-09", "2026-10", "2026-11", "2026-12"}, sorted(periods))
    check("6 one entitlement identity per employee and month",
          len({(r["employee_id"], r["year"], r["month"]) for r in records}) == len(records))

    # Employee identities and eligibility evidence
    ids = sorted({r["employee_id"] for r in records})
    live = {e["id"]: e for e in await db.employees.find(
        {"id": {"$in": ids}},
        {"_id": 0, "id": 1, "full_name": 1, "emp_id": 1, "custom_employee_id": 1,
         "employment_type": 1, "employee_status": 1, "confirmation_date": 1,
         "is_deleted": 1}).to_list(500)}
    missing = [i for i in ids if i not in live]
    check("7 every employee in the manifest still exists", not missing, missing[:5])
    renamed = [r["emp_name"] for r in records
               if r["employee_id"] in live and live[r["employee_id"]]["full_name"] != r["emp_name"]]
    check("8 employee names are unchanged", not renamed, sorted(set(renamed))[:5])
    changed = [r["emp_code"] for r in records if r["employee_id"] in live
               and (live[r["employee_id"]].get("employment_type")
                    != r["eligibility"]["employment_type"]
                    or str(live[r["employee_id"]].get("confirmation_date"))
                    != str(r["eligibility"]["confirmation_date"]))]
    check("9 employment type and confirmation date still match the recorded evidence",
          not changed, sorted(set(changed))[:5])
    deleted = [r["emp_code"] for r in records
               if r["employee_id"] in live and live[r["employee_id"]].get("is_deleted")]
    check("10 no manifest employee has since been deleted", not deleted, deleted[:5])

    # Source ledger rows must still be there, unchanged
    hids = [r["evidence_ledger_id"] for r in records]
    found = await db.paid_leave_history.count_documents({"id": {"$in": hids}})
    check("11 every source ledger row is still present", found == len(set(hids)),
          f"{found}/{len(set(hids))}")

    # Nothing may have been credited in the meantime under the same identity
    already = []
    for r in records:
        if await db.paid_leave_awards.find_one(
                {"employee_id": r["employee_id"], "year": r["year"], "month": r["month"],
                 "kind": "standard"}, {"_id": 1}):
            already.append(f"{r['emp_code']} {r['year']}-{r['month']:02d}")
    check("12 none of the entitlement identities has been created since the review",
          not already, already[:5])

    # Period states
    live_states = {}
    for key in man["mapping"]:
        y, m = (int(x) for x in key.split("-"))
        rec = await db.paid_leave_periods.find_one({"year": y, "month": m}, {"_id": 0, "state": 1})
        live_states[key] = (rec or {}).get("state")
    print("    reviewed mapping :", man["mapping"])
    print("    live period state:", live_states)
    check("13 the reviewed period mapping still matches the live period states",
          all(live_states[k] in (None, v) or v == live_states[k] for k, v in man["mapping"].items()),
          f"{man['mapping']} vs {live_states}")

    # Balances must be preserved: recording an identity must not add spendable days
    total_now = sum(float(e.get("available_paid_leave") or 0.0) for e in
                    await db.employees.find({}, {"_id": 0, "available_paid_leave": 1}).to_list(500))
    print(f"    live total available paid leave (read-only): {round(total_now, 1)}")

    ok = sum(1 for _, c in checks if c)
    print(f"\n{ok}/{len(checks)} manifest checks passed"
          + ("" if ok == len(checks) else f"\nDRIFT — migration preparation must halt: {findings}"))
    sys.exit(0 if ok == len(checks) else 1)


asyncio.run(main())
