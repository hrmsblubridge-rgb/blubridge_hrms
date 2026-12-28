# Live API regression for iteration_119 fixes (Additional Employee Information, onboarding backfill)
# REQUIRES a fresh isolated seed: cd /app/backend && python tests/seed_aei_isolated.py  (DB hrms_aei_test)
# Tests are ordered and stateful (one employee aeiuser / aei-emp-6 walks the whole lifecycle).
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE_URL:
    with open("/app/frontend/.env") as fh:
        for line in fh:
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")

EMP_ID = "aei-emp-6"
AADHAAR = "234567890123"
PAN = "ABCDE1234F"
VALUES = {
    "full_name_aadhaar": "TEST_Farhan Ali", "personal_email": "test_farhan@example.com",
    "fathers_name": "TEST_Father", "permanent_address": "TEST_ 1 Test Street, Chennai",
    "date_of_birth": "1995-05-05", "contact_number": "9876500001",
    "emergency_contact_1": "9876500002", "aadhaar_number": AADHAAR, "pan_number": PAN,
    "blood_group": "O+",
}


def _login(u):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": u, "password": "Test@12345"}, timeout=90)
    if r.status_code != 200:
        pytest.skip(f"login failed for {u}: {r.status_code}")
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def hr():
    return _login("aeiadmin")


@pytest.fixture(scope="module")
def emp():
    return _login("aeiuser")


def _emp_info(emp):
    r = requests.get(f"{BASE_URL}/api/employee/additional-info", headers=emp, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def _hr_get(hr, reveal=False):
    r = requests.get(f"{BASE_URL}/api/admin/additional-info/{EMP_ID}", headers=hr,
                     params={"reveal": str(reveal).lower()}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


# Document backfill: my-status creates the missing Passport-size Photograph placeholder
def test_01_my_status_backfills_photo(emp):
    r = requests.get(f"{BASE_URL}/api/onboarding/my-status", headers=emp, timeout=30)
    assert r.status_code == 200, r.text
    docs = r.json()["documents"]
    photo = [d for d in docs if d["document_type"] == "photo"]
    assert len(photo) == 1, f"photo placeholders: {len(photo)}"
    assert photo[0]["status"] == "not_uploaded"
    # second call must not duplicate
    r2 = requests.get(f"{BASE_URL}/api/onboarding/my-status", headers=emp, timeout=30)
    assert len([d for d in r2.json()["documents"] if d["document_type"] == "photo"]) == 1


# Pending documents are human labels, not raw keys
def test_02_pending_labels(emp):
    data = _emp_info(emp)
    pend = data["pending_documents"]
    assert "Passport-size Photograph" in pend, pend
    assert "photo" not in pend


# Upload the remaining required documents (seed uses legacy aadhaar/pan type keys)
def test_03_upload_required_docs(emp):
    for t in ("aadhaar_card", "pan_card", "photo"):
        r = requests.post(f"{BASE_URL}/api/onboarding/upload-document", headers=emp, timeout=30,
                          json={"document_type": t, "file_url": "https://example.test/TEST_doc.jpg",
                                "file_name": f"TEST_{t}.jpg"})
        assert r.status_code == 200, f"{t}: {r.status_code} {r.text}"
    data = _emp_info(emp)
    assert data["documents_submitted"] is True, data["pending_documents"]
    assert data["pending_documents"] == []


# Masked round-trip: draft -> reload (masked) -> submit without retyping
def test_04_draft_then_submit_masked(emp):
    r = requests.post(f"{BASE_URL}/api/employee/additional-info", headers=emp, timeout=30,
                      json={"values": VALUES, "submit": False})
    assert r.status_code == 200, r.text
    reloaded = _emp_info(emp)["values"]
    assert reloaded["aadhaar_number"] == "XXXX XXXX 0123"
    assert reloaded["pan_number"] != PAN and reloaded["pan_number"].endswith("34F")
    r = requests.post(f"{BASE_URL}/api/employee/additional-info", headers=emp, timeout=30,
                      json={"values": reloaded, "submit": True})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "submitted"


def test_05_reveal_has_original(hr):
    v = _hr_get(hr, reveal=True)["values"]
    assert v["aadhaar_number"] == AADHAAR and v["pan_number"] == PAN


# HR Save corrections with masked values (no reveal) keeps the stage and the numbers
def test_06_hr_save_masked_keeps_submitted(hr):
    masked = _hr_get(hr)["values"]
    masked["fathers_name"] = "TEST_Father Corrected"
    r = requests.put(f"{BASE_URL}/api/admin/additional-info/{EMP_ID}", headers=hr, timeout=30,
                     json={"values": masked})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "submitted"
    v = _hr_get(hr, reveal=True)["values"]
    assert v["aadhaar_number"] == AADHAAR and v["pan_number"] == PAN
    assert v["fathers_name"] == "TEST_Father Corrected"


# Return -> employee resubmits masked values without retyping
def test_07_return_and_resubmit_masked(hr, emp):
    r = requests.post(f"{BASE_URL}/api/admin/additional-info/{EMP_ID}/return", headers=hr,
                      timeout=30, json={"reason": "TEST_ please fix address"})
    assert r.status_code == 200 and r.json()["status"] == "returned"
    vals = _emp_info(emp)["values"]
    vals["permanent_address"] = "TEST_ 2 Fixed Street, Chennai"
    r = requests.post(f"{BASE_URL}/api/employee/additional-info", headers=emp, timeout=30,
                      json={"values": vals, "submit": True})
    assert r.status_code == 200, r.text
    v = _hr_get(hr, reveal=True)["values"]
    assert v["aadhaar_number"] == AADHAAR and v["pan_number"] == PAN


# Verify: verified_by_name + phone sync (phone_number empty -> filled)
def test_08_verify_and_phone_sync(hr, emp):
    r = requests.post(f"{BASE_URL}/api/admin/additional-info/{EMP_ID}/verify", headers=hr, timeout=30)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "verified"
    assert d.get("verified_by_name") == "Isolated HR Admin", d.get("verified_by_name")
    assert _emp_info(emp).get("verified_by_name") == "Isolated HR Admin"
    e = requests.get(f"{BASE_URL}/api/employees/{EMP_ID}", headers=hr, timeout=30)
    assert e.status_code == 200, e.text
    ej = e.json()
    assert ej.get("personal_phone") == "9876500001"
    assert ej.get("phone_number") == "9876500001"


# HR Save corrections on a VERIFIED record keeps it Verified
def test_09_hr_save_on_verified_stays_verified(hr):
    masked = _hr_get(hr)["values"]
    r = requests.put(f"{BASE_URL}/api/admin/additional-info/{EMP_ID}", headers=hr, timeout=30,
                     json={"values": masked})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "verified"
    assert _hr_get(hr)["status"] == "verified"


# Existing official phone_number must not be overwritten on a later verify
def test_10_existing_phone_not_overwritten(hr, emp):
    requests.post(f"{BASE_URL}/api/admin/additional-info/{EMP_ID}/return", headers=hr,
                  timeout=30, json={"reason": "TEST_ change phone"})
    vals = _emp_info(emp)["values"]
    vals["contact_number"] = "9876500099"
    r = requests.post(f"{BASE_URL}/api/employee/additional-info", headers=emp, timeout=30,
                      json={"values": vals, "submit": True})
    assert r.status_code == 200, r.text
    r = requests.post(f"{BASE_URL}/api/admin/additional-info/{EMP_ID}/verify", headers=hr, timeout=30)
    assert r.status_code == 200, r.text
    ej = requests.get(f"{BASE_URL}/api/employees/{EMP_ID}", headers=hr, timeout=30).json()
    assert ej.get("personal_phone") == "9876500099"
    assert ej.get("phone_number") == "9876500001"


# Exports: masked vs full content
def test_11_exports(hr, emp):
    import io
    from openpyxl import load_workbook
    for sens, expect in ((False, "XXXX XXXX 0123"), (True, AADHAAR)):
        r = requests.get(f"{BASE_URL}/api/admin/additional-info-export", headers=hr, timeout=60,
                         params={"include_sensitive": str(sens).lower()})
        assert r.status_code == 200
        ws = load_workbook(io.BytesIO(r.content)).active
        flat = [str(c.value) for row in ws.iter_rows() for c in row]
        assert expect in flat
    r = requests.get(f"{BASE_URL}/api/admin/additional-info-export", headers=emp, timeout=30,
                     params={"include_sensitive": "true"})
    assert r.status_code in (401, 403)
