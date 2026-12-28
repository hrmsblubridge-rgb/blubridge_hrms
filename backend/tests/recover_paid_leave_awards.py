"""Controlled paid-leave recovery while ordinary writes are held.

The maintenance pause (PAID_LEAVE_WRITES_PAUSED=1) deliberately blocks award
reconciliation for ordinary app traffic. This operator script is the ONLY path that
may run it while the pause is on: it is not reachable over HTTP, it demands an
explicit operator and a database confirmation, it is idempotent, and it records an
audit row for every recovery it performs.

  python tests/recover_paid_leave_awards.py --year 2026 --month 12            # report only
  PAID_LEAVE_RECOVERY_CONFIRM=<db> python tests/recover_paid_leave_awards.py \
      --year 2026 --month 12 --apply --operator="<name>"
"""
import asyncio
import os
import sys
import uuid

from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
sys.path.insert(0, '/app/backend')

APPLY = "--apply" in sys.argv
OPERATOR = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--operator=")), "")


def _arg(name: str, default=None):
    for i, a in enumerate(sys.argv):
        if a == f"--{name}" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if a.startswith(f"--{name}="):
            return a.split("=", 1)[1]
    return default


async def main():
    from motor.motor_asyncio import AsyncIOMotorClient
    import paid_leave_v2 as plv
    from datetime import datetime, timedelta, timezone

    db_name = os.environ['DB_NAME']
    db = AsyncIOMotorClient(os.environ['MONGO_URL'])[db_name]
    ist = timezone(timedelta(hours=5, minutes=30))
    plv.D.setdefault("db", db)
    plv.D.setdefault("get_ist_now", lambda: datetime.now(ist))

    y, m = int(_arg("year")), int(_arg("month"))
    print(f"Database      : {db_name}")
    print(f"Period        : {plv._month_label(y, m)}")
    print(f"Writes paused : {plv.writes_paused()}")

    awards = await db.paid_leave_awards.find(
        {"year": y, "month": m, "kind": plv.AWARD_KIND}, {"_id": 0}).to_list(20000)
    affected = []
    for aw in awards:
        if aw.get("source") == "legacy_migration":
            continue
        has_effect = await db.paid_leave_history.find_one(
            {"employee_id": aw["employee_id"], "year": y, "month": m,
             "action_type": {"$in": list(plv.CREDIT_ACTIONS)}}, {"_id": 1})
        if not has_effect:
            affected.append(aw)
    print(f"\nAwards recorded: {len(awards)}; incomplete (award without balance/ledger "
          f"effect): {len(affected)}")
    for aw in affected[:50]:
        print(f"  * {aw['employee_id']} {aw.get('emp_name')} award {aw['id']} "
              f"source={aw.get('source')} created={aw.get('created_at')}")

    if not APPLY:
        print("\nREPORT ONLY — nothing was written. Re-run with --apply --operator=\"<name>\" "
              "and PAID_LEAVE_RECOVERY_CONFIRM set to the database name to recover these.")
        return 0
    if not OPERATOR:
        print('REFUSED: --apply requires --operator="<name>".')
        return 2
    if os.environ.get("PAID_LEAVE_RECOVERY_CONFIRM", "") != db_name:
        print(f"REFUSED: PAID_LEAVE_RECOVERY_CONFIRM must equal '{db_name}'.")
        return 2
    if not affected:
        print("\nNothing to recover — already consistent.")
        return 0

    before = {a["employee_id"]: (await db.employees.find_one(
        {"id": a["employee_id"]}, {"_id": 0, "available_paid_leave": 1}) or {}).get("available_paid_leave")
        for a in affected}
    # controlled=True is accepted only here; ordinary app traffic stays paused.
    out = await plv.reconcile_awards(y, m, {"id": f"operator:{OPERATOR}", "full_name": OPERATOR},
                                     controlled=True)
    after = {eid: (await db.employees.find_one({"id": eid}, {"_id": 0, "available_paid_leave": 1})
                   or {}).get("available_paid_leave") for eid in before}
    await db.paid_leave_recovery_audit.insert_one({
        "id": str(uuid.uuid4()), "year": y, "month": m, "operator": OPERATOR,
        "database": db_name, "paused_during_recovery": plv.writes_paused(),
        "repaired": out["repaired"], "employee_ids": out["employee_ids"],
        "balances_before": before, "balances_after": after,
        "at": plv._now().isoformat()})
    print(f"\nRecovered {out['repaired']} credit(s): {out['employee_ids']}")
    for eid in out["employee_ids"]:
        print(f"  {eid}: {before.get(eid)} -> {after.get(eid)}")
    # Post-recovery validation: every award now has exactly one credit effect.
    bad = []
    for aw in await db.paid_leave_awards.find(
            {"year": y, "month": m, "kind": plv.AWARD_KIND}, {"_id": 0}).to_list(20000):
        if aw.get("source") == "legacy_migration":
            continue
        n = await db.paid_leave_history.count_documents(
            {"employee_id": aw["employee_id"], "year": y, "month": m,
             "action_type": {"$in": list(plv.CREDIT_ACTIONS)}})
        if n != 1:
            bad.append((aw["employee_id"], n))
    print("Post-recovery validation: " + ("OK — one credit effect per award"
                                          if not bad else f"MISMATCH {bad}"))
    print("Audit row written to paid_leave_recovery_audit.")
    return 0 if not bad else 3


sys.exit(asyncio.run(main()))
