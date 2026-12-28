"""Two-phase advance settlement check through the real API (isolated runtime only).

The legacy suite asserted this with one frozen date, which cannot hold: reserving a
November advance needs "today" in October, while generating November needs "today" in
November. This script therefore runs in two phases against the frozen-clock harness.

  phase 1 (harness FROZEN_IST=2026-10-24): reserve the advances
  phase 2 (harness FROZEN_IST=2026-11-01): generate November and assert settlement
"""
import os
import sys

import requests
from pymongo import MongoClient

API = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") + "/api"
db = MongoClient("mongodb://localhost:27017")["test_database"]
PHASE = sys.argv[1] if len(sys.argv) > 1 else "1"
PASSED, FAILED = 0, []


def check(name, got, expected):
    global PASSED
    if got == expected:
        PASSED += 1
        print(f"PASS  {name}: {got}")
    else:
        FAILED.append(name)
        print(f"FAIL  {name}: got {got!r} expected {expected!r}")


def token(username, password="Test@123"):
    return requests.post(f"{API}/auth/login",
                         json={"username": username, "password": password}).json()["token"]


def H(t):
    return {"Authorization": f"Bearer {t}"}


def bal(key):
    e = db.employees.find_one({"full_name": f"TEST_PL_{key}"}, {"_id": 0, "available_paid_leave": 1})
    return round(float(e["available_paid_leave"]), 1)


def apply_leave(key, date, split="Full Day"):
    t = token(f"test_pl_{key}")
    return requests.post(f"{API}/employee/leaves/apply", headers=H(t), json={
        "leave_type": "Emergency", "leave_split": split, "start_date": date, "end_date": date,
        "reason": "TEST_PL_ advance settlement check", "consider_as_paid_leave": True})


def admin_token():
    import hashlib
    u = db.users.find_one({"role": {"$in": ["admin", "hr"]}, "username": "advtest_hr"})
    if not u:
        db.users.insert_one({"id": "advtest-hr-id", "username": "advtest_hr",
                             "email": "advtest_hr@example.invalid", "name": "Advance HR",
                             "role": "hr", "is_active": True, "is_first_login": False,
                             "password_hash": hashlib.sha256("Test@123".encode()).hexdigest()})
    return token("advtest_hr")


if PHASE == "1":
    r1 = apply_leave("fulltime0", "2026-11-05")
    r2 = apply_leave("advzero", "2026-11-05", "First Half")
    check("P1a a full-day November advance is accepted in October", r1.status_code, 200)
    check("P1b a half-day November advance is accepted", r2.status_code, 200)
    check("P1c the commitments are held", [bal("fulltime0"), bal("advzero")], [-1.0, -0.5])
else:
    adm = admin_token()
    r = requests.post(f"{API}/admin/paid-leave/generate", headers=H(adm),
                      json={"year": 2026, "month": 11})
    check("P2a November generation runs on 1 November", r.status_code, 200)
    check("P2b the full-day advance settles to zero", bal("fulltime0"), 0.0)
    check("P2c the half-day advance settles to 0.5", bal("advzero"), 0.5)
    check("P2d an employee with no commitment simply gains the credit", bal("fulltime2"), 3.0)
    lv = db.leaves.find_one({"employee_id": db.employees.find_one(
        {"full_name": "TEST_PL_fulltime0"}, {"_id": 0, "id": 1})["id"],
        "reason": {"$regex": "TEST_PL_"}}, {"_id": 0, "advance_settlement": 1})
    check("P2e the request is marked settled", (lv or {}).get("advance_settlement"), "settled")
    r = requests.post(f"{API}/admin/paid-leave/generate", headers=H(adm),
                      json={"year": 2026, "month": 11})
    check("P2f a second generation attempt is refused", r.status_code, 400)
    check("P2g balances are unchanged by the refused attempt",
          [bal("fulltime0"), bal("advzero")], [0.0, 0.5])

print(f"\n{'ALL PASS' if not FAILED else 'FAILURES'} ({PASSED} checks)"
      + (f" — {FAILED}" if FAILED else ""))
sys.exit(1 if FAILED else 0)
