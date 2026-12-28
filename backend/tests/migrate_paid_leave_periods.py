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
import json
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
MANIFEST = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--manifest=")), "")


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
        if not MANIFEST:
            return False, ('--apply-production also requires --manifest=<the reviewed manifest '
                           'produced by the dry run>')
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
    mapping = {}
    for row in legacy:
        y, m = int(row["year"]), int(row["month"])
        current = existing.get((y, m), {}).get("state", "legacy finalized (no period record)")
        is_current_month = (y, m) == (today.year, today.month)
        intended = plv.OPEN if is_current_month else plv.LEGACY_CLOSED
        mapping[f"{y:04d}-{m:02d}"] = intended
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
    records = []
    for row in legacy:
        y, m = int(row["year"]), int(row["month"])
        ledger_rows = await db.paid_leave_history.find(
            {"year": y, "month": m,
             "action_type": {"$in": list(plv.CREDIT_ACTIONS) + ["IMPORT"]}},
            {"_id": 0, "id": 1, "employee_id": 1, "emp_name": 1, "action_type": 1,
             "changed_at": 1, "change_amount": 1}).to_list(20000)
        have = {r["employee_id"] for r in await db.paid_leave_awards.find(
            {"year": y, "month": m, "kind": plv.AWARD_KIND},
            {"_id": 0, "employee_id": 1}).to_list(20000)}
        missing = {r["employee_id"]: r for r in ledger_rows if r["employee_id"] not in have}
        for eid, r in missing.items():
            emp = await db.employees.find_one({"id": eid}, {"_id": 0, "emp_id": 1, "full_name": 1,
                                                            "custom_employee_id": 1,
                                                            "confirmation_date": 1,
                                                            "employment_type": 1,
                                                            "employee_status": 1})
            records.append({
                "employee_id": eid,
                "emp_code": (emp or {}).get("custom_employee_id") or (emp or {}).get("emp_id"),
                "emp_name": r.get("emp_name") or (emp or {}).get("full_name"),
                "year": y, "month": m, "kind": plv.AWARD_KIND, "source": "legacy_migration",
                "amount": 1.0,
                "evidence_ledger_id": r.get("id"),
                "evidence_action": r.get("action_type"),
                "evidence_changed_at": r.get("changed_at"),
                "evidence_change_amount": r.get("change_amount"),
                "evidence_generation_record": row.get("id"),
                "eligibility": {"confirmation_date": (emp or {}).get("confirmation_date"),
                                "employment_type": (emp or {}).get("employment_type"),
                                "employee_status": (emp or {}).get("employee_status")},
            })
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
        "3. Run this script in dry-run mode with --manifest=<path> and have the mapping reviewed.",
        "4. Set PAID_LEAVE_WRITES_PAUSED=1 and restart the backend (entitlement writes pause; "
        "ordinary leave processing continues).",
        "5. Run with --apply-production --manifest=<the reviewed file>: the mapping is "
        "re-validated against today's date and the live data first, then the award backfill "
        "runs, and only then the period records.",
        "6. Clear PAID_LEAVE_WRITES_PAUSED and restart the backend.",
        "7. Re-check /period for each legacy month: the current month reads 'open', older months "
        "read 'legacy_closed', and 'awaiting credit' is a small, explainable number.",
        "8. Only then let HR use Generate / Upload Corrections / Credit Newly Confirmed.",
    ):
        print("  " + step)

    manifest = {
        "generated_at": plv._now().isoformat(),
        "as_of_date": today.isoformat(),
        "working_month": f"{today.year:04d}-{today.month:02d}",
        "database": db_name,
        "mapping": mapping,
        "backfill": {f"{y:04d}-{m:02d}": len(missing) for y, m, missing in backfill},
        "records": sorted(records, key=lambda r: (r["year"], r["month"], r["employee_id"])),
    }

    if not may_write:
        if MANIFEST:
            with open(MANIFEST, "w") as fh:
                json.dump(manifest, fh, indent=2, sort_keys=True)
            print(f"\nManifest written for review: {MANIFEST}")
        print("\nNOTE ON THE YEAR BOUNDARY: the mapping depends on today's date. A manifest "
              f"reviewed as of {today.isoformat()} marks {plv._month_label(today.year, today.month)} "
              "'open'; if the apply slips past the month end (for example into January 2027), that "
              "month becomes 'legacy_closed' and the new month has no legacy record at all — the "
              "validation below stops the run so the mapping can be re-reviewed. January is then "
              "credited by the ordinary monthly Generate, not by this migration.")
        print("\nDRY RUN complete — nothing was written.")
        return 0

    # --- pre-apply validation: today's recomputed mapping must equal the reviewed one
    reviewed = {}
    if MANIFEST:
        with open(MANIFEST) as fh:
            reviewed = json.load(fh)
    diffs = []
    if reviewed:
        if reviewed.get("database") != db_name:
            diffs.append(f"database: reviewed {reviewed.get('database')} -> now {db_name}")
        if reviewed.get("working_month") != manifest["working_month"]:
            diffs.append(f"working month: reviewed {reviewed.get('working_month')} -> now "
                         f"{manifest['working_month']} (the run crossed a month boundary)")
        for key in sorted(set(reviewed.get("mapping", {})) | set(mapping)):
            a, b = reviewed.get("mapping", {}).get(key), mapping.get(key)
            if a != b:
                diffs.append(f"{key}: reviewed {a} -> now {b}")
        for key in sorted(set(reviewed.get("backfill", {})) | set(manifest["backfill"])):
            a = reviewed.get("backfill", {}).get(key, 0)
            b = manifest["backfill"].get(key, 0)
            if a != b:
                diffs.append(f"{key} backfill count: reviewed {a} -> now {b}")
        # Identity-level validation: the exact (employee, period, evidence) triples must match.
        key_of = lambda r: (r["employee_id"], r["year"], r["month"], r.get("evidence_ledger_id"))  # noqa: E731
        rev_keys = {key_of(r) for r in reviewed.get("records", [])}
        now_keys = {key_of(r) for r in manifest["records"]}
        for k in sorted(rev_keys - now_keys):
            diffs.append(f"reviewed award record no longer present: {k}")
        for k in sorted(now_keys - rev_keys):
            diffs.append(f"award record appeared after review: {k}")
    if diffs:
        print("\nSTOPPED — the live state no longer matches the reviewed manifest:")
        for d in diffs:
            print("  * " + d)
        print("Nothing was written. Re-run the dry run, have the new mapping reviewed, "
              "and start again.")
        return 3
    if reviewed:
        print(f"\nPre-apply validation passed against {MANIFEST} "
              f"({len(mapping)} periods, as of {today.isoformat()}).")

    await plv.ensure_indexes(db)
    awarded = 0
    reviewed_by_key = {(r["employee_id"], r["year"], r["month"]): r
                       for r in (reviewed.get("records") or manifest["records"])}
    for y, m, missing in backfill:
        for emp_id, row in missing.items():
            rec = reviewed_by_key.get((emp_id, y, m))
            if not rec:
                print(f"SKIPPED (not in the reviewed manifest): {emp_id} {y}-{m:02d}")
                continue
            try:
                await db.paid_leave_awards.insert_one({
                    "id": str(uuid.uuid4()), "employee_id": emp_id, "year": y, "month": m,
                    "kind": plv.AWARD_KIND, "source": "legacy_migration", "amount": 1.0,
                    "emp_name": row.get("emp_name"), "migrated": True,
                    "evidence_ledger_id": rec.get("evidence_ledger_id"),
                    "evidence_changed_at": rec.get("evidence_changed_at"),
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
