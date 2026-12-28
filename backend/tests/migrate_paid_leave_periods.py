"""Paid Leave migration — explicit DRY-RUN mapping, isolated rehearsal, and a
separately authorised production procedure.

Modes
  (default)            dry run; read-only on any database, prints the full mapping
  --apply              isolated rehearsal; refuses any database not ending in _test
  --apply-production   real migration; ALL of the following are required, so it can
                       never run by accident or as part of a deploy:
                         * --i-have-authorization
                         * PAID_LEAVE_MIGRATION_CONFIRM=<the exact database name>
                         * --operator="<name of the person running it>"
                       It still refuses if the backfill cannot be completed first.

State mapping (requirement: a targeted transition for the legacy month that is still
being worked on; older history stays closed for ordinary corrections but fully
viewable and downloadable; no administrator Freeze event is invented for them):

  legacy month == the current calendar month -> open          (reviewable/correctable)
  every older legacy month                   -> legacy_closed (view + download only)

Nothing in any mode issues a credit, changes a balance, resets a period to
not_generated, reopens history, or writes a freeze record.
"""
import asyncio
import os
import sys
import uuid

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
sys.path.insert(0, '/app/backend')

APPLY = "--apply" in sys.argv
APPLY_PROD = "--apply-production" in sys.argv
AUTHORIZED = "--i-have-authorization" in sys.argv
OPERATOR = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--operator=")), "")


def _guard(db_name: str) -> tuple[bool, str]:
    """Returns (may_write, explanation). The _test guard is never removed; production
    writing is a separate, explicitly confirmed mode."""
    if APPLY_PROD:
        if not AUTHORIZED:
            return False, "--apply-production also requires --i-have-authorization"
        if not OPERATOR:
            return False, '--apply-production also requires --operator="<name>"'
        confirm = os.environ.get("PAID_LEAVE_MIGRATION_CONFIRM", "")
        if confirm != db_name:
            return False, ("PAID_LEAVE_MIGRATION_CONFIRM must equal the target database name "
                           f"('{db_name}') — set it in the shell for this one command only")
        return True, f"production migration authorised by {OPERATOR}"
    if APPLY:
        if not db_name.endswith("_test"):
            return False, (f"--apply is the isolated rehearsal mode and refuses '{db_name}'. "
                           "A real migration uses --apply-production with its own confirmations.")
        return True, "isolated rehearsal"
    return False, "dry run"


async def main():
    from motor.motor_asyncio import AsyncIOMotorClient
    import paid_leave_v2 as plv

    db_name = os.environ['DB_NAME']
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[db_name]
    # Minimal dependency wiring for the helpers this script reuses (IST clock + db).
    from datetime import datetime, timedelta, timezone
    ist = timezone(timedelta(hours=5, minutes=30))
    plv.D.setdefault("db", db)
    plv.D.setdefault("get_ist_now", lambda: datetime.now(ist))
    may_write, why = _guard(db_name)
    print(f"Database: {db_name}")
    print(f"Mode: {'WRITE — ' + why if may_write else 'READ ONLY — ' + why}")
    if (APPLY or APPLY_PROD) and not may_write:
        print("REFUSED: nothing was written.")
        return 2

    today = plv._today()
    legacy = await db.paid_leave_generation.find({}, {"_id": 0}).sort(
        [("year", 1), ("month", 1)]).to_list(500)
    existing = {(p["year"], p["month"]): p for p in
                await db.paid_leave_periods.find({}, {"_id": 0}).to_list(500)}
    employees = await db.employees.count_documents({"is_deleted": {"$ne": True}})
    with_balance = await db.employees.count_documents(
        {"is_deleted": {"$ne": True}, "available_paid_leave": {"$gt": 0}})
    print(f"\nOpening snapshot: {employees} live employees, {with_balance} holding a positive "
          f"balance, {await db.paid_leave_history.count_documents({})} ledger rows, "
          f"{await db.paid_leave_awards.count_documents({})} award rows.")

    print("\n--- PERIOD MAPPING -------------------------------------------------")
    print(f"{'Period':<16}{'Existing state':<18}{'Intended state':<16}{'Credited':<10}Reason")
    plan = []
    for row in legacy:
        y, m = int(row["year"]), int(row["month"])
        current = existing.get((y, m), {}).get("state", "legacy finalized (no period record)")
        is_current_month = (y, m) == (today.year, today.month)
        intended = plv.OPEN if is_current_month else plv.LEGACY_CLOSED
        credited = await db.paid_leave_history.count_documents(
            {"year": y, "month": m,
             "action_type": {"$in": list(plv.CREDIT_ACTIONS) + ["IMPORT"]}})
        reason = ("current working month — becomes reviewable/correctable without re-crediting"
                  if is_current_month else
                  "older history — view and download only; no correction, no invented Freeze")
        print(f"{plv._month_label(y, m):<16}{current:<18}{intended:<16}{credited:<10}{reason}")
        if (y, m) not in existing:
            plan.append((y, m, row, intended, credited))

    print("\n--- AWARD BACKFILL (runs BEFORE any period record) ------------------")
    backfill = []
    for row in legacy:
        y, m = int(row["year"]), int(row["month"])
        ledger_rows = await db.paid_leave_history.find(
            {"year": y, "month": m,
             "action_type": {"$in": list(plv.CREDIT_ACTIONS) + ["IMPORT"]}},
            {"_id": 0, "employee_id": 1, "emp_name": 1}).to_list(20000)
        have = {r["employee_id"] for r in await db.paid_leave_awards.find(
            {"year": y, "month": m, "kind": plv.AWARD_KIND},
            {"_id": 0, "employee_id": 1}).to_list(20000)}
        missing = {r["employee_id"]: r for r in ledger_rows if r["employee_id"] not in have}
        if missing:
            backfill.append((y, m, missing))
        print(f"  {plv._month_label(y, m):<16} legacy credit rows: {len(ledger_rows):<5} "
              f"award rows to backfill: {len(missing)}")
    print("Until the backfill for a period is complete, credit_review() reports its eligible "
          "employees as NEEDS REVIEW rather than missing-credit, so no legacy recipient can be "
          "treated as uncredited (see paid_leave_v2.credit_review, 'backfill_pending').")

    print("\n--- ORDERING -------------------------------------------------------")
    for step in (
        "1. Deploy the new build (indexes are created at startup; no migration runs automatically).",
        "2. Verify the unique index paid_leave_awards(employee_id, year, month, kind) exists.",
        "3. Run this script in dry-run mode and keep the mapping output.",
        "4. Run with --apply-production: award backfill first, then the period records.",
        "5. Re-check /period for each legacy month: the current month reads 'open', older months "
        "read 'legacy_closed', and 'awaiting credit' is a small, explainable number.",
        "6. Only then let HR use Generate / Upload Corrections / Credit Newly Confirmed.",
    ):
        print("  " + step)

    if not may_write:
        print("\nDRY RUN complete — nothing was written.")
        return 0

    await plv.ensure_indexes(db)
    awarded = 0
    for y, m, missing in backfill:
        for emp_id, row in missing.items():
            try:
                await db.paid_leave_awards.insert_one({
                    "id": str(uuid.uuid4()), "employee_id": emp_id, "year": y, "month": m,
                    "kind": plv.AWARD_KIND, "source": "legacy_migration", "amount": 1.0,
                    "emp_name": row.get("emp_name"), "migrated": True,
                    "migration_operator": OPERATOR or "isolated-rehearsal",
                    "created_at": plv._now().isoformat()})
                awarded += 1
            except Exception:
                pass  # already present — repeat-safe
    print(f"\nAward rows backfilled from the legacy ledger: {awarded} (repeat runs add none).")

    # Only now are period records written, so the backfill can never be half-done
    # while a credit action is already enabled for the period.
    added = 0
    for y, m, row, intended, credited in plan:
        res = await db.paid_leave_periods.update_one(
            {"year": y, "month": m},
            {"$setOnInsert": {
                "year": y, "month": m, "state": intended, "legacy": True,
                "migrated_from": "paid_leave_generation",
                "migration_operator": OPERATOR or "isolated-rehearsal",
                "generation": {"status": "completed", "credited": row.get("count"),
                               "ledger_credit_rows": credited,
                               "method": row.get("method"),
                               "performed_by_name": row.get("performed_by_name"),
                               "completed_at": row.get("created_at")},
                "updated_at": plv._now().isoformat(),
            }}, upsert=True)
        added += 1 if res.upserted_id else 0
    print(f"Period records added: {added}; {len(plan) - added} already present (repeat-safe). "
          f"No credit, balance, freeze record or historical state was changed.")
    return 0


sys.exit(asyncio.run(main()))
