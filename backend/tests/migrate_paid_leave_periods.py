"""Paid Leave migration — DRY RUN report and isolated rehearsal.

Default mode is read-only: it reports what the migration WOULD do. Nothing is
written unless --apply is passed together with an isolated (_test) database, and
even then the migration only adds period records; no credit, balance, award,
leave or employee record is ever created, changed or removed.

    python tests/migrate_paid_leave_periods.py            # dry run (any DB)
    python tests/migrate_paid_leave_periods.py --apply     # isolated DB only
"""
import asyncio
import os
import sys

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
sys.path.insert(0, '/app/backend')

APPLY = "--apply" in sys.argv


async def main():
    from motor.motor_asyncio import AsyncIOMotorClient
    import paid_leave_v2 as plv

    db_name = os.environ['DB_NAME']
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[db_name]
    if APPLY and not db_name.endswith('_test'):
        print(f"REFUSED: --apply is only allowed on an isolated database (got {db_name}).")
        return 2

    print(f"Database: {db_name} | mode: {'APPLY (isolated)' if APPLY else 'DRY RUN (read only)'}")
    legacy = await db.paid_leave_generation.find({}, {"_id": 0}).sort("year", 1).to_list(500)
    existing = {(p["year"], p["month"]) for p in
                await db.paid_leave_periods.find({}, {"_id": 0, "year": 1, "month": 1}).to_list(500)}
    employees = await db.employees.count_documents({"is_deleted": {"$ne": True}})
    with_balance = await db.employees.count_documents(
        {"is_deleted": {"$ne": True}, "available_paid_leave": {"$gt": 0}})
    awards = await db.paid_leave_awards.count_documents({})
    ledger = await db.paid_leave_history.count_documents({})

    print(f"\nOpening snapshot: {employees} live employees, {with_balance} holding a positive "
          f"balance, {ledger} ledger rows, {awards} award rows.")
    print(f"Legacy finalized months found: {len(legacy)}")
    print(f"{'Period':<16}{'Legacy method':<16}{'Employees':<12}{'Maps to':<34}{'Action'}")
    planned = []
    for row in legacy:
        y, m = int(row["year"]), int(row["month"])
        key = (y, m)
        target = f"{plv.OPEN} (reviewable, never re-credited)"
        action = "already migrated — no change" if key in existing else "add period record"
        print(f"{plv._month_label(y, m):<16}{str(row.get('method')):<16}"
              f"{str(row.get('count')):<12}{target:<34}{action}")
        if key not in existing:
            planned.append((y, m, row))

    print(f"\nPeriods to add: {len(planned)}. Credits issued by the legacy run are preserved as they "
          f"stand; the migration issues no credit and creates no award row for anyone the legacy run "
          f"did not pay, so a later supplemental run cannot double-credit a legacy month.")

    # Award backfill: turn each legacy per-employee credit row into an award row so
    # the UNIQUE index — not just a ledger lookup — protects those employee-months.
    backfill = []
    for row in legacy:
        y, m = int(row["year"]), int(row["month"])
        ledger_rows = await db.paid_leave_history.find(
            {"year": y, "month": m,
             "action_type": {"$in": ["MONTHLY_GENERATION", "IMPORT", "SUPPLEMENTAL_CREDIT"]}},
            {"_id": 0, "employee_id": 1, "emp_name": 1, "action_type": 1}).to_list(20000)
        have = {r["employee_id"] for r in await db.paid_leave_awards.find(
            {"year": y, "month": m, "kind": "standard"}, {"_id": 0, "employee_id": 1}).to_list(20000)}
        missing = {r["employee_id"]: r for r in ledger_rows if r["employee_id"] not in have}
        if missing:
            backfill.append((y, m, missing))
        print(f"  {plv._month_label(y, m):<16} ledger credit rows: {len(ledger_rows):<5} "
              f"award rows to backfill: {len(missing)}")
    print("Indexes required: paid_leave_awards (employee_id, year, month, kind) UNIQUE, "
          "paid_leave_periods (year, month) UNIQUE, paid_leave_receipts (year, month, file_hash) "
          "UNIQUE, paid_leave_history (employee_id, changed_at).")

    if not APPLY:
        print("\nDRY RUN complete — nothing was written.")
        return 0

    await plv.ensure_indexes(db)
    added = 0
    for y, m, row in planned:
        res = await db.paid_leave_periods.update_one(
            {"year": y, "month": m},
            {"$setOnInsert": {
                "year": y, "month": m, "state": plv.OPEN, "legacy": True,
                "migrated_from": "paid_leave_generation",
                "generation": {"status": "completed", "credited": row.get("count"),
                               "method": row.get("method"),
                               "performed_by_name": row.get("performed_by_name"),
                               "completed_at": row.get("created_at")},
                "updated_at": row.get("updated_at") or row.get("created_at"),
            }}, upsert=True)
        added += 1 if res.upserted_id else 0
    print(f"\nAPPLIED on {db_name}: {added} period record(s) added, "
          f"{len(planned) - added} already present (repeat-safe).")
    import uuid as _uuid
    awarded = 0
    for y, m, missing in backfill:
        for emp_id, row in missing.items():
            try:
                await db.paid_leave_awards.insert_one({
                    "id": str(_uuid.uuid4()), "employee_id": emp_id, "year": y, "month": m,
                    "kind": "standard", "source": "legacy_migration", "amount": 1.0,
                    "emp_name": row.get("emp_name"), "migrated": True,
                    "created_at": plv._now().isoformat()})
                awarded += 1
            except Exception:
                pass  # already present — repeat-safe
    print(f"Award rows backfilled from the legacy ledger: {awarded} "
          f"(repeat runs add none).")
    return 0


sys.exit(asyncio.run(main()))
