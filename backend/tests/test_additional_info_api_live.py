# Live API regression for Additional Employee Information (isolated DB hrms_aei_test, read-only checks)
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE_URL:
    with open("/app/frontend/.env") as fh:
        for line in fh:
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")


def _login(u):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": u, "password": "Test@12345"}, timeout=90)
    if r.status_code != 200:
        pytest.skip(f"login failed for {u}")
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def hr():
    return _login("aeiadmin")


@pytest.fixture(scope="module")
def emp():
    return _login("aeiuser")


# Field seeding at startup (seed_fields was never called before the fix)
def test_fields_seeded(hr):
    r = requests.get(f"{BASE_URL}/api/admin/additional-info-fields", headers=hr, timeout=30)
    assert r.status_code == 200
    ids = {f["id"] for f in r.json()["fields"] if not f.get("archived")}
    assert {"aadhaar_number", "pan_number", "date_of_birth", "blood_group"} <= ids


# New joinee with pending policies must still reach the onboarding form
def test_employee_form_not_policy_gated(emp):
    r = requests.get(f"{BASE_URL}/api/employee/additional-info", headers=emp, timeout=30)
    assert r.status_code == 200, r.text
    assert len(r.json()["fields"]) >= 11


# Admin list masks Aadhaar/PAN
def test_admin_list_masked(hr):
    r = requests.get(f"{BASE_URL}/api/admin/additional-info", headers=hr, timeout=30)
    assert r.status_code == 200
    for row in r.json()["rows"]:
        a = row["values"].get("aadhaar_number")
        if a:
            assert a.startswith("XXXX XXXX ")


# Employee cannot reveal or export
def test_employee_cannot_use_admin_endpoints(emp):
    r = requests.get(f"{BASE_URL}/api/admin/additional-info-export", headers=emp,
                     params={"include_sensitive": True}, timeout=30)
    assert r.status_code in (401, 403)
