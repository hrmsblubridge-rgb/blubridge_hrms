"""Isolated tests for Additional Employee Information.

Runs entirely against a dedicated database (hrms_aei_test) with synthetic
employees. The live hrms_blubridge database is never opened.
"""
import asyncio
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

import employee_additional_info as aei  # noqa: E402

TEST_DB = "hrms_aei_unit"
EMP = {"id": "syn-emp-1", "employee_id": "SYN001", "full_name": "Synthetic Tester",
       "department": "Engineering", "email": "syn1@test.local", "is_deleted": False}
ACTOR_HR = {"id": "syn-hr", "full_name": "Synthetic HR", "role": "hr"}
ACTOR_EMP = {"id": "syn-u1", "full_name": "Synthetic Tester", "role": "employee",
             "employee_id": "syn-emp-1"}

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(("PASS  " if cond else "FAIL  ") + name + (f" :: {extra}" if extra and not cond else ""))


async def main():
    assert os.environ.get("EMPLOYEE_PII_KEY"), "EMPLOYEE_PII_KEY missing from the environment"
    client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    db = client[TEST_DB]
    assert db.name not in ("hrms_blubridge", os.environ.get("DB_NAME") or ""), \
        "refusing to run against the live or currently-served database"
    for c in (aei.FIELDS, aei.SUBS, aei.AUDIT, "employees", "onboarding_documents",
              "notifications", "audit_logs"):
        await db[c].delete_many({})
    await db.employees.insert_one(dict(EMP))

    notes = []

    async def _note(*a, **k):
        notes.append(a)

    aei.D.update({
        "db": db,
        "get_ist_now": lambda: datetime.now(),
        "get_current_user": lambda: None,
        "require_any_admin": lambda u: None,
        "emp_display_id": lambda e: e.get("employee_id"),
        "required_documents": [{"type": "photo", "required": True}],
        "notify_employee": _note,
    })

    # --- seeding
    await aei.seed_fields()
    fields = await aei.active_fields()
    check("11 initial fields seeded", len(fields) == 11, len(fields))
    check("Aadhaar + PAN are classified sensitive",
          all(f["access"] == "sensitive" for f in fields
              if f["id"] in ("aadhaar_number", "pan_number")))
    # idempotent seeding: an administrator's change survives a restart
    await db[aei.FIELDS].update_one({"id": "blood_group"}, {"$set": {"label": "Blood Type"}})
    await aei.seed_fields()
    f = await db[aei.FIELDS].find_one({"id": "blood_group"})
    check("re-seeding does not reset administrator changes", f["label"] == "Blood Type")

    # --- validation
    by_id = {f["id"]: f for f in fields}
    check("Aadhaar rejects a short number", aei.validate(by_id["aadhaar_number"], "123") is not None)
    check("PAN rejects a bad format", aei.validate(by_id["pan_number"], "ABC12") is not None)
    check("PAN accepts a valid value", aei.validate(by_id["pan_number"], "ABCDE1234F") is None)
    check("future date of birth rejected",
          aei.validate(by_id["date_of_birth"], "2099-01-01") is not None)

    good = {
        "full_name_aadhaar": "Synthetic Tester", "personal_email": "syn1@personal.test",
        "fathers_name": "Tester Senior", "permanent_address": "12 Test Street, Bengaluru",
        "date_of_birth": "1992-04-18", "contact_number": "9876543210",
        "emergency_contact_1": "9876500000", "aadhaar_number": "123412341234",
        "pan_number": "abcde1234f", "blood_group": "O+",
    }

    # --- draft, then submit
    draft = await aei.save_submission(EMP["id"], EMP, {"fathers_name": "Partial"}, False, ACTOR_EMP)
    check("incomplete draft is allowed", draft["status"] == aei.DRAFT, draft.get("status"))
    try:
        await aei.save_submission(EMP["id"], EMP, {"fathers_name": "Partial"}, True, ACTOR_EMP)
        check("submitting an incomplete form is blocked", False)
    except Exception as e:
        check("submitting an incomplete form is blocked", "required" in str(e).lower(), str(e)[:80])

    sub = await aei.save_submission(EMP["id"], EMP, good, True, ACTOR_EMP)
    check("complete form submits", sub["status"] == aei.SUBMITTED, sub.get("status"))

    raw = await db[aei.SUBS].find_one({"employee_id": EMP["id"]})
    check("Aadhaar stored encrypted, not in clear",
          raw["values"]["aadhaar_number"].startswith("enc:v1:")
          and "123412341234" not in str(raw["values"]))
    check("PAN stored encrypted", raw["values"]["pan_number"].startswith("enc:v1:"))
    check("PAN normalised to upper case",
          aei.decrypt(raw["values"]["pan_number"]) == "ABCDE1234F")

    masked = await aei.get_submission(EMP["id"])
    check("masked by default", masked["values"]["aadhaar_number"] == "XXXX XXXX 1234"
          and masked["values"]["pan_number"] != "ABCDE1234F", masked["values"]["aadhaar_number"])
    revealed = await aei.get_submission(EMP["id"], reveal=True)
    check("authorised reveal returns the full value",
          revealed["values"]["aadhaar_number"] == "123412341234")

    # --- employee cannot edit while it is with HR
    try:
        await aei.save_submission(EMP["id"], EMP, good, False, ACTOR_EMP)
        check("employee locked out while pending verification", False)
    except Exception as e:
        check("employee locked out while pending verification", "HR" in str(e), str(e)[:60])

    # --- return for correction requires a remark
    try:
        await aei.return_submission(EMP["id"], "", ACTOR_HR)
        check("returning without a remark is blocked", False)
    except Exception as e:
        check("returning without a remark is blocked", "remark" in str(e).lower() or "reason" in str(e).lower(), str(e)[:60])
    r = await aei.return_submission(EMP["id"], "Please re-check the Aadhaar name spelling", ACTOR_HR)
    check("returned for correction", r["status"] == aei.RETURNED)
    again = await aei.save_submission(EMP["id"], EMP, {**good, "fathers_name": "Tester Sr"},
                                      True, ACTOR_EMP)
    check("employee can resubmit after a return", again["status"] == aei.SUBMITTED)

    # --- verification synchronises the profile
    v = await aei.verify_submission(EMP["id"], ACTOR_HR)
    check("verified", v["status"] == aei.VERIFIED)
    emp = await db.employees.find_one({"id": EMP["id"]})
    check("profile synchronised on verification",
          emp.get("date_of_birth") and emp.get("blood_group") == "O+", emp.get("blood_group"))
    check("live profile stores no clear-text Aadhaar", "123412341234" not in str(emp))
    check("employee notified", len(notes) >= 1, len(notes))

    # --- field configuration
    new = await db[aei.FIELDS].find_one({"id": "blood_group"})
    await db[aei.FIELDS].update_one({"id": "blood_group"}, {"$set": {"archived": True, "active": False}})
    act = await aei.active_fields()
    check("archived field drops out of the active form",
          "blood_group" not in {f["id"] for f in act})
    kept = await aei.get_submission(EMP["id"])
    check("archived field keeps its stored value",
          any(f["id"] == "blood_group" for f in kept["archived_fields"])
          and kept["values"].get("blood_group") == "O+")
    await db[aei.FIELDS].update_one({"id": "blood_group"}, {"$set": {"archived": False, "active": True}})
    check("restore keeps the same field identity",
          (await db[aei.FIELDS].find_one({"id": "blood_group"}))["id"] == new["id"])

    # --- masked round-trip (the value that came back masked must not be re-validated)
    masked_now = await aei.get_submission(EMP["id"])
    round_trip = {**good, "aadhaar_number": masked_now["values"]["aadhaar_number"],
                  "pan_number": masked_now["values"]["pan_number"],
                  "fathers_name": "Tester Senior II"}
    await aei.save_submission(EMP["id"], EMP, round_trip, False, ACTOR_HR)
    after = await aei.get_submission(EMP["id"], reveal=True)
    check("masked Aadhaar/PAN survive a save without re-typing",
          after["values"]["aadhaar_number"] == "123412341234"
          and after["values"]["pan_number"] == "ABCDE1234F"
          and after["values"]["fathers_name"] == "Tester Senior II")

    # --- export
    rows = [await aei.get_submission(EMP["id"])]
    all_f = await aei.all_fields()
    masked_x = await aei.export_excel(rows, all_f, include_sensitive=False)
    check("masked export produced", masked_x[:2] == b"PK" and b"123412341234" not in masked_x)
    full_rows = [await aei.get_submission(EMP["id"], reveal=True)]
    full_x = await aei.export_excel(full_rows, all_f, include_sensitive=True)
    check("authorised full export produced", full_x[:2] == b"PK" and len(full_x) > 1000)

    # --- formula injection
    await db[aei.SUBS].update_one({"employee_id": EMP["id"]},
                                  {"$set": {"values.fathers_name": "=cmd()|calc"}})
    inj = await aei.get_submission(EMP["id"])
    check("formula injection neutralised", aei._safe(inj["values"]["fathers_name"]).startswith("'="))

    await db[aei.AUDIT].insert_one({"probe": 1})
    print("\n%d passed / %d checks" % (sum(1 for _, ok, _ in results if ok), len(results)))
    client.close()
    if any(not ok for _, ok, _ in results):
        sys.exit(1)


asyncio.run(main())
