# API Key Management + automation endpoints spot-check (isolated hrms_apikey_test DB)
import os
import uuid
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
TAG = uuid.uuid4().hex[:6].upper()


@pytest.fixture(scope="module")
def admin():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"username": "admin", "password": "HrAdmin@2109"})
    if r.status_code != 200:
        pytest.skip("admin login failed")
    s.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return s


@pytest.fixture(scope="module")
def keys(admin):
    out = {}
    for op in ("employee.create", "employee.deactivate"):
        r = admin.post(f"{BASE_URL}/api/settings/api-keys",
                       json={"name": f"TEST_{op}_{TAG}", "operation": op})
        assert r.status_code == 200, r.text
        out[op] = r.json()
    yield out
    for d in out.values():
        admin.delete(f"{BASE_URL}/api/settings/api-keys/{d['key']['id']}")


def _call(path, key, body):
    return requests.post(f"{BASE_URL}/api/automation/employees/{path}", json=body,
                         headers={"Authorization": f"Bearer {key}"})


# Admin key management
class TestAdminKeys:
    def test_create_returns_secret_and_docs(self, keys):
        c = keys["employee.create"]
        assert c["api_key"].startswith(f"bbk_{c['key']['key_id']}.")
        assert c["documentation"]["api_url"].endswith("/api/automation/employees/create")
        assert c["documentation"]["api_url"].startswith("http")
        d = keys["employee.deactivate"]["documentation"]
        fields = [f["field"] for f in d["required_fields"]]
        for f in ("employee_id", "action", "inactive_type", "relieving_date"):
            assert f in fields
        assert not any(f.startswith("employee.") for f in fields)

    def test_list_masks_secret(self, admin, keys):
        r = admin.get(f"{BASE_URL}/api/settings/api-keys")
        assert r.status_code == 200
        secret = keys["employee.create"]["api_key"].split(".", 1)[1]
        assert secret not in r.text
        assert "secret_hash" not in r.text and "salt" not in r.text

    def test_invalid_operation_rejected(self, admin):
        r = admin.post(f"{BASE_URL}/api/settings/api-keys", json={"name": "TEST_bad", "operation": "employee.delete"})
        assert r.status_code == 400

    def test_edit_cannot_change_operation(self, admin, keys):
        kid = keys["employee.create"]["key"]["id"]
        r = admin.put(f"{BASE_URL}/api/settings/api-keys/{kid}",
                      json={"name": f"TEST_edited_{TAG}", "operation": "employee.deactivate"})
        assert r.status_code == 200
        g = admin.get(f"{BASE_URL}/api/settings/api-keys/{kid}").json()
        assert g["key"]["name"] == f"TEST_edited_{TAG}"
        assert g["key"]["operation"] == "employee.create"

    def test_employee_role_forbidden(self):
        r = requests.get(f"{BASE_URL}/api/settings/api-keys")
        assert r.status_code in (401, 403)

    def test_download_docs_no_secret(self, admin, keys):
        kid = keys["employee.deactivate"]["key"]["id"]
        r = admin.get(f"{BASE_URL}/api/settings/api-keys/{kid}/documentation?download=true")
        assert r.status_code == 200
        assert "attachment" in r.headers.get("content-disposition", "")
        assert keys["employee.deactivate"]["api_key"].split(".", 1)[1] not in r.text


# Automation endpoints
class TestAutomation:
    def test_create_and_deactivate_flow(self, admin, keys):
        ck = keys["employee.create"]["api_key"]
        dk = keys["employee.deactivate"]["api_key"]
        cid = f"BBT{TAG}"
        body = {"request_id": f"TEST-req-{TAG}", "action": "create", "employee": {
            "full_name": f"TEST_ Api {TAG}", "official_email": f"test_api_{TAG.lower()}@example.com",
            "custom_employee_id": cid, "date_of_joining": "2027-01-05",
            "designation": "Research Associate", "department": "Research Unit",
            "team": "Framework - Parallelism", "office_location": "Chennai"}}
        # wrong-scope key -> 403
        r = _call("create", dk, body)
        assert r.status_code == 403 and r.json()["error_code"] == "OPERATION_NOT_PERMITTED"
        r = _call("create", ck, body)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["success"] and j["username"] and j["temporary_password"]
        assert j["password_change_required"] is True and "credential_delivery" in j
        # create key on deactivate -> 403
        dbody = {"request_id": f"TEST-deact-{TAG}", "employee_id": cid, "action": "deactivate",
                 "inactive_type": "Relieved", "relieving_date": "2027-02-01"}
        r = _call("deactivate", ck, dbody)
        assert r.status_code == 403
        r = _call("deactivate", dk, dbody)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "Inactive"
        emps = admin.get(f"{BASE_URL}/api/employees", params={"search": cid}).json()
        lst = emps.get("employees", emps) if isinstance(emps, dict) else emps
        match = [e for e in lst if e.get("custom_employee_id") == cid]
        assert match, "employee record must still exist after deactivation"
        assert match[0]["employee_status"] == "Inactive"

    def test_usage_history_no_secrets(self, admin, keys):
        kid = keys["employee.create"]["key"]["id"]
        r = admin.get(f"{BASE_URL}/api/settings/api-keys/{kid}/usage")
        assert r.status_code == 200
        rows = r.json()["usage"]
        assert len(rows) >= 2
        txt = r.text
        assert keys["employee.create"]["api_key"].split(".", 1)[1] not in txt
        assert "temporary_password" not in txt and "password" not in txt.lower()

    def test_disabled_then_revoked_key_401(self, admin, keys):
        kid = keys["employee.deactivate"]["key"]["id"]
        dk = keys["employee.deactivate"]["api_key"]
        assert admin.post(f"{BASE_URL}/api/settings/api-keys/{kid}/disable").status_code == 200
        assert _call("deactivate", dk, {"request_id": "x"}).status_code == 401
        assert admin.post(f"{BASE_URL}/api/settings/api-keys/{kid}/reactivate").status_code == 200
        rot = admin.post(f"{BASE_URL}/api/settings/api-keys/{kid}/rotate").json()
        assert _call("deactivate", dk, {"request_id": "x"}).status_code == 401  # old secret dead
        assert admin.post(f"{BASE_URL}/api/settings/api-keys/{kid}/revoke").status_code == 200
        assert _call("deactivate", rot["api_key"], {"request_id": "x"}).status_code == 401
        assert admin.post(f"{BASE_URL}/api/settings/api-keys/{kid}/rotate").status_code == 400
