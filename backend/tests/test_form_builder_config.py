"""Isolated tests for the dynamic form builder corrections.

Runs against a dedicated database (hrms_aei_builder) with synthetic employees only.
"""
import asyncio
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))
from fastapi import HTTPException  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

import employee_additional_info as aei  # noqa: E402

TEST_DB = "hrms_aei_builder"
EMP = {"id": "bld-emp-1", "employee_id": "BLD001", "full_name": "Builder Tester",
       "department": "Engineering", "is_deleted": False}
HR = {"id": "bld-hr", "full_name": "Builder HR", "role": "hr"}
EMPU = {"id": "bld-u1", "full_name": "Builder Tester", "role": "employee",
        "employee_id": "bld-emp-1"}
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("PASS  " if cond else "FAIL  ") + name + (f" :: {extra}" if extra and not cond else ""))


def raises(fn, needle):
    try:
        fn()
        return False
    except HTTPException as e:
        return needle.lower() in str(e.detail).lower()


async def main():
    client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    db = client[TEST_DB]
    assert db.name not in ("hrms_blubridge", os.environ.get("DB_NAME") or "")
    for c in (aei.FIELDS, aei.SUBS, aei.AUDIT, "employees"):
        await db[c].delete_many({})
    await db.employees.insert_one(dict(EMP))

    async def _note(*a, **k):
        return None

    aei.D.update({"db": db, "get_ist_now": lambda: datetime.now(),
                  "emp_display_id": lambda e: e.get("employee_id"),
                  "required_documents": [{"type": "photo", "label": "Photo", "required": True}],
                  "notify_employee": _note})
    await aei.seed_fields()

    # ---- legacy option shape is read as structured options with stable ids
    bg = await db[aei.FIELDS].find_one({"id": "blood_group"})
    opts = aei.field_options(bg)
    check("legacy string options are normalised", len(opts) == 9 and opts[0]["id"] == "A+"
          and opts[0]["label"] == "A+", opts[:1])
    check("legacy option id equals its original label (values stay attached)",
          all(o["id"] == o["label"] for o in opts))
    check("a dropdown is detected as option based", aei.is_option_field(aei.shape(bg)))
    check("a checkbox without options stays a yes/no checkbox",
          not aei.is_option_field({"type": "checkbox", "options": None}))
    check("a checkbox with options becomes a group",
          aei.is_option_field({"type": "checkbox", "options": ["Yes", "No"]}))

    # ---- option validation
    check("blank option rejected", raises(lambda: aei.clean_options([{"label": "  "}], "X"),
                                         "cannot be blank"))
    check("duplicate option rejected",
          raises(lambda: aei.clean_options([{"label": "A+"}, {"label": " a+ "}], "X"),
                 "more than once"))
    cleaned = aei.clean_options([{"id": "o1", "label": "  Bengaluru  "},
                                 {"id": "o2", "label": "Chennai", "archived": True}], "City")
    check("option labels are trimmed and order is renumbered",
          cleaned[0]["label"] == "Bengaluru" and cleaned[0]["order"] == 1
          and cleaned[1]["archived"] is True)
    check("an archived option keeps its id", cleaned[1]["id"] == "o2")

    # ---- a custom option field and its employee values
    await db[aei.FIELDS].insert_one({
        "id": "work_city", "label": "Work City", "type": "text", "required": False,
        "order": 20, "options": None, "validation": None, "access": None,
        "active": True, "archived": False, "config_version": 1})
    fields = await aei.active_fields()
    city = next(f for f in fields if f["id"] == "work_city")
    check("a text field accepts free text", aei.validate(city, "Chennai") is None)

    good = {"full_name_aadhaar": "Builder Tester", "personal_email": "bld@test.local",
            "fathers_name": "Tester Senior", "permanent_address": "1 Test Road",
            "date_of_birth": "1990-01-01", "contact_number": "9876543210",
            "emergency_contact_1": "9876500000", "aadhaar_number": "123412341234",
            "pan_number": "ABCDE1234F", "blood_group": "O+", "work_city": "Chennai"}
    await aei.save_submission(EMP["id"], EMP, good, True, EMPU)
    await aei.verify_submission(EMP["id"], HR)
    check("submission with a dropdown value verified",
          (await aei.get_submission(EMP["id"]))["status"] == aei.VERIFIED)

    # ---- Text -> Dropdown with options that do not include the stored value
    await db[aei.FIELDS].update_one({"id": "work_city"}, {"$set": {
        "type": "dropdown",
        "options": aei.clean_options([{"id": "c1", "label": "Bengaluru"},
                                      {"id": "c2", "label": "Hyderabad"},
                                      {"id": "c3", "label": "Mumbai"}], "Work City")},
        "$inc": {"config_version": 1}})
    after = await aei.get_submission(EMP["id"])
    check("an incompatible legacy value survives a type change",
          after["values"]["work_city"] == "Chennai")
    check("the legacy value is flagged, not rewritten", "work_city" in after["legacy_values"])
    check("a verified record stays verified after a type change", after["status"] == aei.VERIFIED)

    # ---- an unrelated edit must not force a correction of the untouched legacy value
    await aei.save_submission(EMP["id"], EMP, {"personal_email": "new@test.local"}, False, HR)
    kept = await aei.get_submission(EMP["id"])
    check("editing an unrelated field leaves the legacy value alone",
          kept["values"]["work_city"] == "Chennai"
          and kept["values"]["personal_email"] == "new@test.local")

    # ---- a new value must match the configured options
    fields = await aei.active_fields()
    city = next(f for f in fields if f["id"] == "work_city")
    check("a value outside the options is rejected",
          "not one of the current options" in (aei.validate(city, "Pune") or ""))
    check("a configured option id is accepted", aei.validate(city, "c2") is None)
    await aei.save_submission(EMP["id"], EMP, {"work_city": "c2"}, False, HR)
    now = await aei.get_submission(EMP["id"])
    check("the stored value is the option id, displayed as its label",
          now["values"]["work_city"] == "c2" and now["display_values"]["work_city"] == "Hyderabad")

    # ---- renaming an option keeps the employee association
    await db[aei.FIELDS].update_one({"id": "work_city", "options.id": "c2"},
                                    {"$set": {"options.$.label": "Hyderabad (Hitec City)"},
                                     "$inc": {"config_version": 1}})
    renamed = await aei.get_submission(EMP["id"])
    check("renaming an option keeps the association and shows the new label",
          renamed["values"]["work_city"] == "c2"
          and renamed["display_values"]["work_city"] == "Hyderabad (Hitec City)")

    # ---- removing an option is archival only
    await db[aei.FIELDS].update_one({"id": "work_city", "options.id": "c2"},
                                    {"$set": {"options.$.archived": True},
                                     "$inc": {"config_version": 1}})
    removed = await aei.get_submission(EMP["id"])
    check("a removed option keeps the employee value and its label",
          removed["values"]["work_city"] == "c2"
          and removed["display_values"]["work_city"] == "Hyderabad (Hitec City)")
    fields = await aei.active_fields()
    city = next(f for f in fields if f["id"] == "work_city")
    check("a removed option can no longer be chosen",
          aei.validate(city, "c2") is not None and aei.validate(city, "c1") is None)

    # ---- Dropdown -> Checkbox group
    await db[aei.FIELDS].update_one({"id": "work_city"},
                                    {"$set": {"type": "checkbox"}, "$inc": {"config_version": 1}})
    fields = await aei.active_fields()
    city = next(f for f in fields if f["id"] == "work_city")
    check("the options survive the switch to a checkbox group",
          len(city["active_options"]) == 2 and city["option_based"])
    check("a checkbox group accepts several options",
          aei.validate(city, ["c1", "c3"]) is None)
    check("a checkbox group rejects an unknown option",
          aei.validate(city, ["c1", "zz"]) is not None)
    await aei.save_submission(EMP["id"], EMP, {"work_city": ["c1", "c3"]}, False, HR)
    multi = await aei.get_submission(EMP["id"])
    check("multiple selections are stored and displayed as labels",
          multi["values"]["work_city"] == ["c1", "c3"]
          and multi["display_values"]["work_city"] == "Bengaluru, Mumbai")

    # ---- Checkbox group -> Text keeps everything
    await db[aei.FIELDS].update_one({"id": "work_city"},
                                    {"$set": {"type": "text"}, "$inc": {"config_version": 1}})
    as_text = await aei.get_submission(EMP["id"])
    check("switching to text does not convert the multiple selections",
          as_text["values"]["work_city"] == ["c1", "c3"])
    stored = await db[aei.FIELDS].find_one({"id": "work_city"})
    check("the options are retained for reuse after switching to text",
          len(aei.field_options(stored)) == 3)

    # ---- required becomes mandatory prospectively only
    await db[aei.SUBS].update_one({"employee_id": EMP["id"]},
                                  {"$set": {"status": aei.VERIFIED}})
    await db[aei.FIELDS].update_one({"id": "work_city"},
                                    {"$set": {"required": True, "type": "dropdown"},
                                     "$inc": {"config_version": 1}})
    still = await aei.get_submission(EMP["id"])
    check("a newly mandatory field does not invalidate a verified record",
          still["status"] == aei.VERIFIED)
    await db[aei.SUBS].update_one({"employee_id": EMP["id"]},
                                  {"$unset": {"values.work_city": ""},
                                   "$set": {"status": aei.RETURNED}})
    try:
        await aei.save_submission(EMP["id"], EMP, dict(good, work_city=""), True, EMPU)
        check("a new submission must satisfy the newly mandatory field", False)
    except HTTPException as e:
        check("a new submission must satisfy the newly mandatory field",
              "work city" in str(e.detail).lower(), str(e.detail)[:90])

    # ---- Excel shows labels, never internal ids
    await db[aei.FIELDS].update_one({"id": "work_city"}, {"$set": {"required": False}})
    await aei.save_submission(EMP["id"], EMP, {"work_city": "c1"}, False, HR)
    rows = [await aei.get_submission(EMP["id"])]
    xls = await aei.export_excel(rows, await aei.all_fields(), include_sensitive=False)
    import openpyxl
    import io as _io
    ws = openpyxl.load_workbook(_io.BytesIO(xls)).active
    cells = [str(c.value) for c in next(ws.iter_rows(min_row=2, max_row=2))]
    check("the export shows the option label, not the option id",
          "Bengaluru" in cells and "c1" not in cells, cells)

    # ---- seeding stays idempotent with the new option shape
    await aei.seed_fields()
    bg2 = await db[aei.FIELDS].find_one({"id": "blood_group"})
    check("a restart does not reset the configuration",
          aei.field_options(bg2)[0]["id"] == aei.field_options(bg)[0]["id"])

    print("\n%d passed / %d checks" % (sum(1 for _, ok in results if ok), len(results)))
    client.close()
    if any(not ok for _, ok in results):
        sys.exit(1)


asyncio.run(main())
