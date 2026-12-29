"""API-level checks for the dynamic form builder corrections.

Runs against the backend while it is bound to the ISOLATED hrms_aei_test database
(synthetic data only). It refuses to run against the live database.
"""
import os
import sys

import requests

BASE = "https://blubridge-rgb-import.preview.emergentagent.com"
HR = {"username": "aeiadmin", "password": "Test@12345"}
EMPLOYEE = {"username": "aeiuser", "password": "Test@12345"}
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("PASS  " if cond else "FAIL  ") + name + (f" :: {extra}" if extra and not cond else ""))


def token(creds):
    r = requests.post(f"{BASE}/api/auth/login", json=creds, timeout=30)
    r.raise_for_status()
    return r.json()["token"]


def main():
    assert os.environ.get("DB_NAME") == "hrms_aei_test", \
        "the backend must be bound to the isolated hrms_aei_test database"
    hr = {"Authorization": f"Bearer {token(HR)}"}
    emp = {"Authorization": f"Bearer {token(EMPLOYEE)}"}

    listing = requests.get(f"{BASE}/api/admin/additional-info-fields", headers=hr, timeout=30).json()
    fields = {f["id"]: f for f in listing["fields"]}
    check("the field list exposes every supported type", len(listing.get("types") or []) == 8,
          listing.get("types"))
    check("options come back in the structured shape",
          isinstance(fields["blood_group"]["options"], list)
          and fields["blood_group"]["options"][0]["id"] == "A+")
    check("the list reports the active options separately",
          len(fields["blood_group"]["active_options"]) == 9)

    # --- an employee may not configure the form
    r = requests.get(f"{BASE}/api/admin/additional-info-fields", headers=emp, timeout=30)
    check("an employee cannot read the field configuration", r.status_code == 403, r.status_code)
    r = requests.post(f"{BASE}/api/admin/additional-info-fields", headers=emp,
                      json={"label": "Hack", "type": "text"}, timeout=30)
    check("an employee cannot create a field", r.status_code == 403, r.status_code)

    # --- a dropdown needs options
    r = requests.post(f"{BASE}/api/admin/additional-info-fields", headers=hr,
                      json={"label": "Shift Preference", "type": "dropdown"}, timeout=30)
    check("a dropdown without options is rejected", r.status_code == 400
          and "at least one option" in r.json().get("detail", ""), r.text[:120])

    # --- create a dropdown with options
    r = requests.post(f"{BASE}/api/admin/additional-info-fields", headers=hr,
                      json={"label": "Shift Preference", "type": "dropdown", "required": False,
                            "order": 30,
                            "options": [{"label": " Morning "}, {"label": "Evening"},
                                        {"label": "Night"}]}, timeout=30)
    check("a dropdown with options is created", r.status_code == 200, r.text[:160])
    field = r.json()["field"]
    fid = field["id"]
    check("option labels are trimmed on creation",
          [o["label"] for o in field["options"]] == ["Morning", "Evening", "Night"],
          field["options"])

    # --- duplicate and blank options are rejected, nothing is changed
    for payload, needle, name in (
        ({"options": [{"label": "Morning"}, {"label": "morning"}]}, "more than once", "duplicate"),
        ({"options": [{"label": "Morning"}, {"label": "   "}]}, "cannot be blank", "blank"),
    ):
        r = requests.put(f"{BASE}/api/admin/additional-info-fields/{fid}", headers=hr,
                         json={**payload, "config_version": field["config_version"]}, timeout=30)
        check(f"a {name} option is rejected", r.status_code == 400
              and needle in r.json().get("detail", ""), r.text[:120])
    now = requests.get(f"{BASE}/api/admin/additional-info-fields", headers=hr, timeout=30).json()
    unchanged = next(f for f in now["fields"] if f["id"] == fid)
    check("a rejected save leaves the stored options untouched",
          [o["label"] for o in unchanged["options"]] == ["Morning", "Evening", "Night"]
          and unchanged["config_version"] == field["config_version"])

    # --- full edit: label, type, required, order and options together
    r = requests.put(f"{BASE}/api/admin/additional-info-fields/{fid}", headers=hr, json={
        "label": "Preferred Shift", "type": "checkbox", "required": True, "order": 31,
        "options": [{"id": unchanged["options"][0]["id"], "label": "Morning Shift"},
                    {"id": unchanged["options"][1]["id"], "label": "Evening"},
                    {"id": unchanged["options"][2]["id"], "label": "Night", "archived": True},
                    {"label": "Rotational"}],
        "config_version": unchanged["config_version"]}, timeout=30)
    check("label, type, required, order and options save together", r.status_code == 200, r.text[:160])
    saved = r.json()["field"]
    check("the field identity is unchanged", saved["id"] == fid)
    check("every setting was applied",
          saved["label"] == "Preferred Shift" and saved["type"] == "checkbox"
          and saved["required"] is True and saved["order"] == 31, saved)
    check("a renamed option keeps its id",
          saved["options"][0]["id"] == unchanged["options"][0]["id"]
          and saved["options"][0]["label"] == "Morning Shift")
    check("a removed option is archived, not deleted",
          any(o["archived"] and o["label"] == "Night" for o in saved["options"]))
    check("a new option was added", any(o["label"] == "Rotational" for o in saved["options"]))

    # --- stale edits are refused
    r = requests.put(f"{BASE}/api/admin/additional-info-fields/{fid}", headers=hr,
                     json={"label": "Stale", "config_version": unchanged["config_version"]}, timeout=30)
    check("a stale configuration edit is refused", r.status_code == 409, r.status_code)

    # --- switching away from an option type keeps the options for reuse
    r = requests.put(f"{BASE}/api/admin/additional-info-fields/{fid}", headers=hr,
                     json={"type": "text", "config_version": saved["config_version"]}, timeout=30)
    as_text = r.json()["field"]
    check("switching to text keeps the configured options",
          len(as_text["options"]) == 4 and as_text["type"] == "text", as_text.get("type"))
    r = requests.put(f"{BASE}/api/admin/additional-info-fields/{fid}", headers=hr,
                     json={"type": "dropdown", "config_version": as_text["config_version"]}, timeout=30)
    back = r.json()["field"]
    check("switching back to dropdown reuses the same options",
          len(back["active_options"]) == 3 and back["type"] == "dropdown")

    # --- Aadhaar / PAN safeguards
    aad = fields["aadhaar_number"]
    for payload, name in (({"type": "dropdown"}, "type"), ({"required": False}, "mandatory status"),
                          ({"active": False}, "visibility")):
        r = requests.put(f"{BASE}/api/admin/additional-info-fields/aadhaar_number", headers=hr,
                         json={**payload, "config_version": aad["config_version"]}, timeout=30)
        check(f"the Aadhaar {name} cannot be weakened", r.status_code == 400
              and "protected field" in r.json().get("detail", ""), r.text[:120])
    r = requests.delete(f"{BASE}/api/admin/additional-info-fields/pan_number", headers=hr, timeout=30)
    check("a protected field cannot be archived", r.status_code == 400
          and "protected field" in r.json().get("detail", ""), r.text[:120])
    r = requests.put(f"{BASE}/api/admin/additional-info-fields/pan_number", headers=hr,
                     json={"label": "PAN Number (Income Tax)",
                           "config_version": fields["pan_number"]["config_version"]}, timeout=30)
    check("a protected field can still be relabelled", r.status_code == 200, r.text[:120])
    check("relabelling keeps the security classification",
          r.json()["field"]["access"] == "sensitive")
    requests.put(f"{BASE}/api/admin/additional-info-fields/pan_number", headers=hr,
                 json={"label": "PAN Number",
                       "config_version": r.json()["field"]["config_version"]}, timeout=30)

    # --- repeated saves do not duplicate anything
    before = len(requests.get(f"{BASE}/api/admin/additional-info-fields", headers=hr,
                              timeout=30).json()["fields"])
    cur = requests.get(f"{BASE}/api/admin/additional-info-fields", headers=hr, timeout=30).json()
    cur_field = next(f for f in cur["fields"] if f["id"] == fid)
    for _ in range(3):
        requests.put(f"{BASE}/api/admin/additional-info-fields/{fid}", headers=hr,
                     json={"label": "Preferred Shift", "options": cur_field["options"],
                           "config_version": cur_field["config_version"]}, timeout=30)
    after = requests.get(f"{BASE}/api/admin/additional-info-fields", headers=hr, timeout=30).json()
    again = next(f for f in after["fields"] if f["id"] == fid)
    check("repeated saves create no duplicate field or option",
          len(after["fields"]) == before and len(again["options"]) == len(cur_field["options"]))

    # --- the employee form reflects the configuration
    me = requests.get(f"{BASE}/api/employee/additional-info", headers=emp, timeout=30).json()
    shift = next((f for f in me["fields"] if f["id"] == fid), None)
    check("the new dropdown reaches the employee form",
          shift and [o["label"] for o in shift["active_options"]]
          == ["Morning Shift", "Evening", "Rotational"], shift and shift.get("active_options"))

    # make sure the record is editable by the employee before the next two checks
    requests.post(f"{BASE}/api/admin/additional-info/aei-emp-6/return", headers=hr,
                  json={"reason": "Automated check: please confirm your shift preference."},
                  timeout=30)
    r = requests.post(f"{BASE}/api/employee/additional-info", headers=emp,
                      json={"submit": False, "values": {fid: "not-an-option"}}, timeout=30)
    check("an invalid option is rejected by the backend", r.status_code == 400
          and "not one of the current options" in r.json().get("detail", ""), r.text[:140])

    opt_id = shift["active_options"][0]["id"]
    r = requests.post(f"{BASE}/api/employee/additional-info", headers=emp,
                      json={"submit": False, "values": {fid: opt_id}}, timeout=30)
    check("a valid option is accepted and shown by its label", r.status_code == 200
          and r.json()["display_values"].get(fid) == "Morning Shift", r.text[:140])

    # --- clean up the synthetic field (isolated database only)
    requests.delete(f"{BASE}/api/admin/additional-info-fields/{fid}", headers=hr, timeout=30)

    print("\n%d passed / %d checks" % (sum(1 for _, ok in results if ok), len(results)))
    if any(not ok for _, ok in results):
        sys.exit(1)


main()
