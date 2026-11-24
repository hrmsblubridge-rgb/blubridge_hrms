"""Mandatory Policy Acknowledgement — backend integration tests (LOCAL test_database only).

Seeds TESTPA_* synthetic records via pymongo, drives the API on localhost:8001,
and removes only the records it created. Requires POLICY_ACK_ENFORCEMENT_ENABLED=true.
"""
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
BASE = "http://localhost:8001/api"
PFX = "TESTPA"
PWD = "Testpa@123"
IST = timezone(timedelta(hours=5, minutes=30))


def _db():
    url, name = os.environ["MONGO_URL"], os.environ["DB_NAME"]
    assert "localhost" in url and name == "test_database", "Refusing to run outside the local test database"
    return MongoClient(url)[name]


db = _db()
H = lambda p: hashlib.sha256(p.encode()).hexdigest()  # noqa: E731
RUN = uuid.uuid4().hex[:6]
DEPT_A = {"id": f"{PFX}_dept_a_{RUN}", "name": f"{PFX} Dept A {RUN}"}
DEPT_B = {"id": f"{PFX}_dept_b_{RUN}", "name": f"{PFX} Dept B {RUN}"}
POL_ALL = f"{PFX.lower()}_all_{RUN}"
POL_DEPT = f"{PFX.lower()}_depta_{RUN}"


def _mk_user(key, role, dept, with_employee=True):
    emp_id = f"{PFX}_emp_{key}_{RUN}" if with_employee else None
    if with_employee:
        db.employees.insert_one({"id": emp_id, "full_name": f"{PFX} {key}", "department": dept["name"],
                                 "team": "QA", "designation": "Tester", "employee_status": "Active",
                                 "is_deleted": False, "official_email": f"{key}.{RUN}@testpa.invalid"})
    db.users.insert_one({"id": f"{PFX}_user_{key}_{RUN}", "username": f"testpa_{key}_{RUN}",
                         "email": f"{key}.{RUN}@testpa.invalid", "password_hash": H(PWD), "name": f"{PFX} {key}",
                         "role": role, "employee_id": emp_id, "is_active": True, "onboarding_status": "approved",
                         "is_first_login": False, "created_at": datetime.now(IST).isoformat()})
    return f"testpa_{key}_{RUN}", emp_id


def _login(username):
    r = requests.post(f"{BASE}/auth/login", json={"username": username, "password": PWD}, timeout=20)
    assert r.status_code == 200, r.text
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return s


@pytest.fixture(scope="module")
def env():
    db.departments.insert_many([dict(DEPT_A, is_deleted=False), dict(DEPT_B, is_deleted=False)])
    now = datetime.now(IST).isoformat()
    for pid, mode, depts in ((POL_ALL, "all", []), (POL_DEPT, "selected", [DEPT_A["id"]])):
        db.policies.insert_one({"id": pid, "name": f"{PFX} Policy {pid}", "category": "QA", "version": "0.0",
                                "applicable_to": "QA", "applicability_mode": mode, "applicable_departments": depts,
                                "content": {"overview": "seed", "sections": []}, "created_at": now, "updated_at": now})
    users = {
        "new": _mk_user("new", "employee", DEPT_A),
        "old": _mk_user("old", "employee", DEPT_B),
        "hr": _mk_user("hr", "hr", DEPT_B, with_employee=False),
        "hremp": _mk_user("hremp", "hr", DEPT_B),
        "sys": _mk_user("sys", "system_admin", DEPT_B, with_employee=False),
    }
    hr = _login(users["hr"][0])
    for pid in (POL_ALL, POL_DEPT):
        assert hr.put(f"{BASE}/policies/{pid}/draft", json={"version": "1.0", "content": {
            "overview": f"{pid} v1", "sections": [{"title": "Rule", "text": "Be good"}]}}).status_code == 200
        assert hr.post(f"{BASE}/policies/{pid}/publish", json={}).status_code == 200, pid
    yield {"users": users, "hr": hr}
    test_emp = [u[1] for u in users.values() if u[1]]
    db.policy_ack_records.delete_many({"employee_id": {"$in": test_emp}})
    db.policy_acknowledgements.delete_many({"employee_id": {"$in": test_emp}})
    db.policy_views.delete_many({"employee_id": {"$in": test_emp}})
    db.audit_logs.delete_many({"user_id": {"$in": [f"{PFX}_user_{k}_{RUN}" for k in users]}})
    db.policy_versions.delete_many({"policy_id": {"$in": [POL_ALL, POL_DEPT]}})
    db.policies.delete_many({"id": {"$in": [POL_ALL, POL_DEPT]}})
    uids = [f"{PFX}_user_{k}_{RUN}" for k in users]
    db.auth_sessions.delete_many({"user_id": {"$in": uids}})
    db.users.delete_many({"id": {"$in": uids}})
    db.employees.delete_many({"id": {"$in": test_emp}})
    db.departments.delete_many({"id": {"$in": [DEPT_A["id"], DEPT_B["id"]]}})


def _status(s):
    r = s.get(f"{BASE}/policy-compliance/status")
    assert r.status_code == 200, r.text
    return r.json()


def _ack_all(s):
    for p in _status(s)["pending"]:
        assert s.post(f"{BASE}/policies/{p['policy_id']}/view", json={"version_id": p["version_id"]}).status_code == 200
        r = s.post(f"{BASE}/policies/{p['policy_id']}/acknowledge", json={"version_id": p["version_id"]})
        assert r.status_code == 200, r.text


def _blocked(r):
    return r.status_code == 403 and isinstance(r.json().get("detail"), dict) and \
        r.json()["detail"].get("code") == "POLICY_ACKNOWLEDGEMENT_REQUIRED"


def test_new_employee_restricted_then_restored(env):
    s = _login(env["users"]["new"][0])
    st = _status(s)
    ids = {p["policy_id"] for p in st["pending"]}
    assert st["enforcement_enabled"] and {POL_ALL, POL_DEPT} <= ids
    # Allowed: dashboard, policies, documents; blocked: attendance, leave
    assert s.get(f"{BASE}/employee/dashboard").status_code != 403
    assert s.get(f"{BASE}/policies").status_code == 200
    assert s.get(f"{BASE}/onboarding/my-status").status_code != 403 or not _blocked(s.get(f"{BASE}/onboarding/my-status"))
    assert s.get(f"{BASE}/auth/me").status_code == 200
    r = s.get(f"{BASE}/employee/attendance")
    assert _blocked(r) and r.json()["detail"]["pending_count"] == len(ids)
    assert _blocked(s.get(f"{BASE}/holidays"))
    # Opening is not acknowledging; ack before view is rejected
    pol = next(p for p in st["pending"] if p["policy_id"] == POL_ALL)
    r = s.post(f"{BASE}/policies/{POL_ALL}/acknowledge", json={"version_id": pol["version_id"]})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "POLICY_NOT_VIEWED"
    s.get(f"{BASE}/policies/{POL_ALL}")
    assert POL_ALL in {p["policy_id"] for p in _status(s)["pending"]}
    # Partial completion keeps restriction
    s.post(f"{BASE}/policies/{POL_ALL}/view", json={"version_id": pol["version_id"]})
    r = s.post(f"{BASE}/policies/{POL_ALL}/acknowledge", json={"version_id": pol["version_id"]})
    assert r.status_code == 200 and r.json()["pending_count"] == len(ids) - 1
    assert _blocked(s.get(f"{BASE}/employee/attendance"))
    # Duplicate submission is idempotent
    r2 = s.post(f"{BASE}/policies/{POL_ALL}/acknowledge", json={"version_id": pol["version_id"]})
    assert r2.status_code == 200 and r2.json()["already_acknowledged"] is True
    assert db.policy_ack_records.count_documents({"policy_id": POL_ALL, "employee_id": env["users"]["new"][1]}) == 1
    _ack_all(s)
    assert _status(s)["pending_count"] == 0
    assert not _blocked(s.get(f"{BASE}/employee/attendance"))
    # Fresh login: unchanged policies are not required again
    s2 = _login(env["users"]["new"][0])
    assert _status(s2)["pending_count"] == 0


def test_existing_employee_v2_draft_then_publish(env):
    s = _login(env["users"]["old"][0])
    _ack_all(s)
    assert _status(s)["pending_count"] == 0
    hr = env["hr"]
    v1 = db.policies.find_one({"id": POL_ALL})["current_version_id"]
    assert hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "2.0", "content": {
        "overview": "v2", "sections": [{"title": "T"}]}}).status_code == 200
    assert _status(s)["pending_count"] == 0 and not _blocked(s.get(f"{BASE}/employee/attendance"))
    assert hr.post(f"{BASE}/policies/{POL_ALL}/publish", json={"expected_current_version_id": v1}).status_code == 200
    # Same (stale) session is restricted on the very next protected request
    assert _blocked(s.get(f"{BASE}/employee/attendance"))
    st = _status(s)
    assert [p["policy_id"] for p in st["pending"]] == [POL_ALL] and st["pending"][0]["version"] == "2.0"
    # v1 acknowledgement is preserved
    emp = env["users"]["old"][1]
    assert db.policy_ack_records.find_one({"policy_id": POL_ALL, "employee_id": emp, "policy_version_id": v1})
    assert db.policy_versions.find_one({"id": v1})["status"] == "superseded"
    # Stale version rejected
    r = s.post(f"{BASE}/policies/{POL_ALL}/acknowledge", json={"version_id": v1})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "POLICY_VERSION_STALE"
    # Concurrent publish with an outdated expectation is rejected
    hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "2.1", "content": {"overview": "x", "sections": [{"title": "T"}]}})
    assert hr.post(f"{BASE}/policies/{POL_ALL}/publish", json={"expected_current_version_id": v1}).status_code == 409
    hr.delete(f"{BASE}/policies/{POL_ALL}/draft")
    _ack_all(s)
    assert _status(s)["pending_count"] == 0 and not _blocked(s.get(f"{BASE}/employee/attendance"))
    assert db.policy_ack_records.count_documents({"policy_id": POL_ALL, "employee_id": emp}) == 2


def test_applicability_transfer_and_removal(env):
    s = _login(env["users"]["old"][0])  # Dept B → dept-A policy not applicable
    _ack_all(s)
    assert POL_DEPT not in {p["policy_id"] for p in _status(s)["pending"]}
    emp = env["users"]["old"][1]
    db.employees.update_one({"id": emp}, {"$set": {"department": DEPT_A["name"]}})
    assert POL_DEPT in {p["policy_id"] for p in _status(s)["pending"]}
    assert _blocked(s.get(f"{BASE}/employee/attendance"))
    db.employees.update_one({"id": emp}, {"$set": {"department": DEPT_B["name"]}})
    assert _status(s)["pending_count"] == 0
    # HR assigns dept-A policy to Dept B too → newly applicable; removal → no longer blocking
    hr = env["hr"]
    assert hr.put(f"{BASE}/policies/{POL_DEPT}", json={"applicability_mode": "selected",
                  "applicable_departments": [DEPT_A["id"], DEPT_B["id"]]}).status_code == 200
    assert _blocked(s.get(f"{BASE}/employee/attendance"))
    assert hr.put(f"{BASE}/policies/{POL_DEPT}", json={"applicability_mode": "selected",
                  "applicable_departments": [DEPT_A["id"]]}).status_code == 200
    assert not _blocked(s.get(f"{BASE}/employee/attendance"))
    # Withdrawn policy stops blocking; restore brings it back
    hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "3.0", "content": {"overview": "v3", "sections": [{"title": "T"}]}})
    hr.post(f"{BASE}/policies/{POL_ALL}/publish", json={})
    assert _blocked(s.get(f"{BASE}/employee/attendance"))
    assert hr.post(f"{BASE}/policies/{POL_ALL}/withdraw", json={"reason": "QA"}).status_code == 200
    assert not _blocked(s.get(f"{BASE}/employee/attendance"))
    assert hr.post(f"{BASE}/policies/{POL_ALL}/withdraw", json={"restore": True}).status_code == 200
    assert _blocked(s.get(f"{BASE}/employee/attendance"))
    _ack_all(s)


def test_security_and_admin_safeguards(env):
    emp = _login(env["users"]["new"][0])
    _ack_all(emp)
    # Ordinary employee and system_admin cannot publish or save drafts
    assert emp.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "9", "content": {"sections": []}}).status_code == 403
    assert emp.post(f"{BASE}/policies/{POL_ALL}/publish", json={}).status_code == 403
    sysadm = _login(env["users"]["sys"][0])
    assert sysadm.post(f"{BASE}/policies/{POL_ALL}/publish", json={}).status_code == 403
    # Published content cannot be overwritten in place
    hr = env["hr"]
    assert hr.put(f"{BASE}/policies/{POL_ALL}", json={"content": {"overview": "hack"}}).status_code == 400
    # HR admin WITH an employee record must acknowledge too, keeps only policy-management access
    hremp = _login(env["users"]["hremp"][0])
    assert _status(hremp)["pending_count"] > 0
    assert hremp.get(f"{BASE}/policies/{POL_ALL}/versions").status_code == 200
    assert hremp.get(f"{BASE}/admin/policy-acknowledgements/summary").status_code == 200
    assert _blocked(hremp.get(f"{BASE}/employees"))
    assert _blocked(hremp.get(f"{BASE}/attendance"))
    _ack_all(hremp)
    assert not _blocked(hremp.get(f"{BASE}/employees"))
    # HR without an employee record is never locked out
    assert not _blocked(hr.get(f"{BASE}/employees"))
    # Employee ack is always recorded for the caller only (no employee_id input honoured)
    rec = db.policy_ack_records.find_one({"policy_id": POL_ALL, "employee_id": env["users"]["new"][1]})
    assert rec and rec["user_id"] == f"{PFX}_user_new_{RUN}" and rec["ack_source"] == "employee_portal"


def test_legacy_acknowledgements(env):
    s = _login(env["users"]["new"][0])
    _ack_all(s)
    emp = env["users"]["new"][1]
    pol = db.policies.find_one({"id": POL_DEPT})
    db.policy_ack_records.delete_many({"policy_id": POL_DEPT, "employee_id": emp})
    lid = f"{PFX}_legacy_{RUN}"
    # Timestamp-only legacy ack (even AFTER publication) is not evidence of the exact content
    db.policy_acknowledgements.insert_one({"id": lid, "policy_id": POL_DEPT, "employee_id": emp,
                                           "acknowledged_at": datetime.now(IST).isoformat()})
    assert POL_DEPT in {p["policy_id"] for p in _status(s)["pending"]}
    # Version label without a content hash is still not enough
    db.policy_acknowledgements.update_one({"id": lid}, {"$set": {"policy_version": pol["version"]}})
    assert POL_DEPT in {p["policy_id"] for p in _status(s)["pending"]}
    # Wrong hash rejected; exact version + content hash recognised
    db.policy_acknowledgements.update_one({"id": lid}, {"$set": {"policy_content_hash": "deadbeef"}})
    assert POL_DEPT in {p["policy_id"] for p in _status(s)["pending"]}
    db.policy_acknowledgements.update_one({"id": lid}, {"$set": {"policy_content_hash": pol["current_content_hash"]}})
    assert POL_DEPT not in {p["policy_id"] for p in _status(s)["pending"]}
    legacy = db.policy_acknowledgements.find_one({"id": lid})
    assert "policy_version_id" not in legacy  # never rewritten
    # A newly published version never inherits a legacy ack
    hr = env["hr"]
    hr.put(f"{BASE}/policies/{POL_DEPT}/draft", json={"version": "1.5", "content": {"overview": "n", "sections": [{"title": "T"}]}})
    assert hr.post(f"{BASE}/policies/{POL_DEPT}/publish", json={}).status_code == 200
    assert POL_DEPT in {p["policy_id"] for p in _status(s)["pending"]}
    assert db.policy_acknowledgements.find_one({"id": lid}) == legacy
    _ack_all(s)


def test_draft_validation_and_content_preservation(env):
    hr = env["hr"]
    db.policies.update_one({"id": POL_ALL}, {"$set": {"content.extra_note": "keep-me"}})
    for bad in ({"sections": []}, {"sections": "nope"}, {"sections": [{"text": "no title"}]},
                {"sections": [{"title": "T", "table": {"headers": ["a"], "rows": "x"}}]}, "not-an-object"):
        r = hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "8.0", "content": bad})
        assert r.status_code == 400, (bad, r.text)
    cur = db.policies.find_one({"id": POL_ALL})
    r = hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": cur["version"], "content": {"sections": [{"title": "T"}]}})
    assert r.status_code == 400  # re-using the published label
    r = hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "8.0", "content": {
        "overview": "o", "sections": [{"title": "T", "text": "line1\nline2", "items": ["a"], "table": {"headers": ["h"], "rows": [["c"]]}}]}})
    assert r.status_code == 200 and r.json()["content"]["extra_note"] == "keep-me"
    assert r.json()["content"]["sections"][0]["text"] == "line1\nline2"
    # Draft save leaves the published version untouched
    after = db.policies.find_one({"id": POL_ALL})
    assert after["current_version_id"] == cur["current_version_id"] and after["content"] == cur["content"]
    hr.delete(f"{BASE}/policies/{POL_ALL}/draft")
    assert db.policy_versions.find_one({"policy_id": POL_ALL, "version": "8.0"})["status"] == "discarded"


def test_manager_exception_is_narrow(env):
    hremp = _login(env["users"]["hremp"][0])
    hr = env["hr"]
    hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "9.0", "content": {"sections": [{"title": "T"}]}})
    hr.post(f"{BASE}/policies/{POL_ALL}/publish", json={})
    assert _status(hremp)["pending_count"] > 0
    for path in ("/dashboard/stats", "/departments", "/policies", f"/policies/{POL_ALL}/versions",
                 "/admin/policy-acknowledgements/summary", "/auth/me", "/notifications"):
        assert not _blocked(hremp.get(f"{BASE}{path}")), path
    assert _blocked(hremp.post(f"{BASE}/admin/policy-acknowledgement/send-test", json={}))
    assert _blocked(hremp.post(f"{BASE}/admin/policy-acknowledgement/run-now", json={}))
    assert _blocked(hremp.put(f"{BASE}/admin/policy-acknowledgement/settings", json={}))
    for path in ("/employees", "/attendance", "/leaves", "/holidays", "/audit-logs", "/settings/designations"):
        assert _blocked(hremp.get(f"{BASE}{path}")), path
    # Recovery: the pending HR-employee can still correct applicability (audited)
    r = hremp.put(f"{BASE}/policies/{POL_DEPT}", json={"applicability_mode": "selected", "applicable_departments": [DEPT_A["id"]]})
    assert r.status_code == 200
    assert db.audit_logs.find_one({"user_id": f"{PFX}_user_hremp_{RUN}", "action": "policy_ack_manager_exception"})
    _ack_all(hremp)


def test_notifications_exception_scope(env):
    s = _login(env["users"]["old"][0])
    hr = env["hr"]
    hr.put(f"{BASE}/policies/{POL_ALL}/draft", json={"version": "10.0", "content": {"sections": [{"title": "T"}]}})
    hr.post(f"{BASE}/policies/{POL_ALL}/publish", json={})
    assert _status(s)["pending_count"] > 0
    mine, other = f"{PFX}_n_mine_{RUN}", f"{PFX}_n_other_{RUN}"
    db.notifications.insert_many([
        {"id": mine, "user_id": f"{PFX}_user_old_{RUN}", "title": "t", "message": f"{PFX} mine", "read": False,
         "created_at": datetime.now(IST).isoformat()},
        {"id": other, "user_id": f"{PFX}_user_new_{RUN}", "title": "t", "message": f"{PFX} other", "read": False,
         "created_at": datetime.now(IST).isoformat()}])
    try:
        ids = {n["id"] for n in s.get(f"{BASE}/notifications").json()}
        assert mine in ids and other not in ids
        assert s.put(f"{BASE}/notifications/{other}/read").status_code == 404
        assert s.put(f"{BASE}/notifications/{mine}/read").status_code == 200
        assert s.delete(f"{BASE}/notifications/{other}").status_code == 404
        assert db.notifications.find_one({"id": other})
        assert s.delete(f"{BASE}/notifications/{mine}").status_code == 200
        assert _blocked(s.get(f"{BASE}/employee/profile"))
    finally:
        db.notifications.delete_many({"id": {"$in": [mine, other]}})
    _ack_all(s)
