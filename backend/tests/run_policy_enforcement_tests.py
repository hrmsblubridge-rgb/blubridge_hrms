#!/usr/bin/env python3
"""Functional test matrix for mandatory one-time policy acknowledgement (ISOLATED test DB)."""
import json
import os
import sys

import requests
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv('/app/backend/.env')
BASE = "http://localhost:8001/api"
db = MongoClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
assert os.environ['DB_NAME'].endswith('_test')

RESTRICTED = ["/employee/attendance", "/employee/leaves", "/employee/star-rewards/me"]
ALLOWED = ["/employee/dashboard", "/policies", "/policy-compliance/status", "/employee/profile",
           "/notifications", "/employee-profile/documents"]
results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  — {extra}" if extra else ""))


def login(u, p="Test@1234"):
    r = requests.post(f"{BASE}/auth/login", json={"username": u, "password": p}, timeout=60)
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def status(h):
    return requests.get(f"{BASE}/policy-compliance/status", headers=h, timeout=60).json()


def blocked(h, path):
    r = requests.get(f"{BASE}{path}", headers=h, timeout=60)
    body = {}
    try:
        body = r.json()
    except Exception:
        pass
    code = (body.get("detail") or {}).get("code") if isinstance(body.get("detail"), dict) else None
    return r.status_code == 403 and code == "POLICY_ACKNOWLEDGEMENT_REQUIRED"


def reachable(h, path):
    return requests.get(f"{BASE}{path}", headers=h, timeout=60).status_code == 200


admin = login("admin", "HrAdmin@2109")

# ---- Test 1 & 2: employee whose legacy acknowledgements cover everything
h1 = login("allacked")
s1 = status(h1)
check("T1 all-acked employee has 0 pending (legacy acks honoured)", s1["pending_count"] == 0, json.dumps(s1)[:160])
check("T1 all-acked employee reaches restricted modules", all(reachable(h1, p) for p in RESTRICTED))
h1b = login("allacked")  # second login
check("T2 repeat login still unrestricted", status(h1b)["pending_count"] == 0)
check("T2 no duplicate ack rows created",
      db.policy_acknowledgements.count_documents({"employee_id": db.users.find_one({"username": "allacked"})["employee_id"]}) == 3
      and db.policy_ack_records.count_documents({}) == 0)

# ---- Test 3: partially acknowledged
h2 = login("partial")
s2 = status(h2)
check("T3 partial employee has exactly 1 pending", s2["pending_count"] == 1,
      ",".join(p["name"] for p in s2["pending"]))
check("T3 previously acknowledged policies are not re-requested",
      all(p["policy_id"] != "pol-global-1" for p in s2["pending"]))

# ---- Test 5/6/7/8: restriction surface
check("T5 dashboard + policy pages reachable while pending", all(reachable(h2, p) for p in ALLOWED))
check("T6/T7/T8 restricted employee APIs return POLICY_ACKNOWLEDGEMENT_REQUIRED",
      all(blocked(h2, p) for p in RESTRICTED))

# ---- Test 9/10: acknowledge remaining policies → access restored
h3 = login("noneacked")
s3 = status(h3)
check("T5b un-acked employee has 3 pending", s3["pending_count"] == 3)
pending_ids = [p["policy_id"] for p in s3["pending"]]
first = pending_ids[0]
requests.post(f"{BASE}/policies/{first}/view", json={}, headers=h3, timeout=60)
r = requests.post(f"{BASE}/policies/{first}/acknowledge", json={}, headers=h3, timeout=60)
check("T9 acknowledging one policy keeps the restriction",
      r.status_code == 200 and status(h3)["pending_count"] == 2 and blocked(h3, RESTRICTED[0]))
for pid in pending_ids[1:]:
    requests.post(f"{BASE}/policies/{pid}/view", json={}, headers=h3, timeout=60)
    requests.post(f"{BASE}/policies/{pid}/acknowledge", json={}, headers=h3, timeout=60)
s3b = status(h3)
check("T10 final acknowledgement restores access immediately (same session)",
      s3b["pending_count"] == 0 and all(reachable(h3, p) for p in RESTRICTED), json.dumps(s3b)[:120])

# idempotent re-acknowledge must not duplicate
r = requests.post(f"{BASE}/policies/{first}/acknowledge", json={}, headers=h3, timeout=60)
eid3 = db.users.find_one({"username": "noneacked"})["employee_id"]
check("Duplicate acknowledge is idempotent",
      r.json().get("already_acknowledged") is True
      and db.policy_ack_records.count_documents({"employee_id": eid3, "policy_id": first}) == 1)

# ---- Test 4: employee with no applicable policies
db.policies.update_many({"id": {"$in": ["pol-global-1", "pol-global-2"]}},
                        {"$set": {"applicability_mode": "selected",
                                  "applicable_departments": [db.departments.find_one({"name": "Research Unit"})["id"],
                                                             db.departments.find_one({"name": "Product"})["id"]]}})
db.settings.update_one({"_id": "policy_compliance_epoch"}, {"$inc": {"epoch": 1}}, upsert=True)
h4 = login("nopolicy")
s4 = status(h4)
check("T4 employee with zero applicable policies is unrestricted",
      s4["pending_count"] == 0 and all(reachable(h4, p) for p in RESTRICTED), json.dumps(s4)[:120])
db.policies.update_many({"id": {"$in": ["pol-global-1", "pol-global-2"]}},
                        {"$set": {"applicability_mode": "all", "applicable_departments": []}})
db.settings.update_one({"_id": "policy_compliance_epoch"}, {"$inc": {"epoch": 1}}, upsert=True)

# ---- Test 11: admin assigns a new mandatory policy to a department
db.policies.insert_one({"id": "pol-new-research", "name": "New Research Policy", "category": "General",
                        "version": "1.0", "applicability_mode": "selected",
                        "applicable_departments": [db.departments.find_one({"name": "Research Unit"})["id"]],
                        "content": {"overview": "x", "sections": [{"title": "New", "text": "y"}]},
                        "created_at": "2026-12-23", "updated_at": "2026-12-23"})
requests.get(f"{BASE}/policies", headers=admin, timeout=60)   # admin view (no write)
db.settings.update_one({"_id": "policy_compliance_epoch"}, {"$inc": {"epoch": 1}}, upsert=True)
h1c = login("allacked")
s1c = status(h1c)
check("T11 new department policy without a baseline version is not yet enforced",
      s1c["pending_count"] == 0, json.dumps(s1c)[:140])
# give it a published baseline the way startup_sync/publish would
import hashlib as _h, json as _j, uuid as _u
c = db.policies.find_one({"id": "pol-new-research"})["content"]
vid = str(_u.uuid4())
db.policy_versions.insert_one({"id": vid, "policy_id": "pol-new-research", "version": "1.0",
                               "status": "published", "source": "admin_publish",
                               "content": c, "content_hash": _h.sha256(_j.dumps(c, sort_keys=True).encode()).hexdigest(),
                               "published_at": "2026-12-23T10:00:00+05:30"})
db.policies.update_one({"id": "pol-new-research"}, {"$set": {
    "current_version_id": vid, "current_version_source": "admin_publish",
    "current_content_hash": _h.sha256(_j.dumps(c, sort_keys=True).encode()).hexdigest()}})
db.settings.update_one({"_id": "policy_compliance_epoch"}, {"$inc": {"epoch": 1}}, upsert=True)
s1d = status(login("allacked"))
check("T11 published new policy becomes pending for that department only",
      s1d["pending_count"] == 1 and s1d["pending"][0]["policy_id"] == "pol-new-research", json.dumps(s1d)[:140])
check("T11 other department is unaffected by the new Research policy",
      all(p["policy_id"] != "pol-new-research" for p in status(login("nopolicy"))["pending"]))
check("T11 earlier acknowledgements untouched",
      db.policy_acknowledgements.count_documents({"employee_id": db.users.find_one({"username": "allacked"})["employee_id"]}) == 3)

# ---- Test 13: new version of an already-acknowledged policy requires a fresh ack
pol = db.policies.find_one({"id": "pol-global-1"})
newc = {"overview": "Code of Conduct overview v2", "sections": [{"title": "Code of Conduct", "text": "Updated body"}]}
vid2 = str(_u.uuid4())
db.policy_versions.update_many({"policy_id": "pol-global-1", "status": "published"},
                               {"$set": {"status": "superseded"}})
db.policy_versions.insert_one({"id": vid2, "policy_id": "pol-global-1", "version": "2.0", "status": "published",
                               "source": "admin_publish", "content": newc,
                               "content_hash": _h.sha256(_j.dumps(newc, sort_keys=True).encode()).hexdigest(),
                               "published_at": "2026-12-23T11:00:00+05:30"})
db.policies.update_one({"id": "pol-global-1"}, {"$set": {
    "version": "2.0", "content": newc, "current_version_id": vid2, "current_version_source": "admin_publish",
    "current_content_hash": _h.sha256(_j.dumps(newc, sort_keys=True).encode()).hexdigest()}})
db.settings.update_one({"_id": "policy_compliance_epoch"}, {"$inc": {"epoch": 1}}, upsert=True)
s1e = status(login("allacked"))
check("T13 only the newly published version becomes pending",
      {p["policy_id"] for p in s1e["pending"]} == {"pol-global-1", "pol-new-research"}, json.dumps(s1e)[:200])
check("T13 historical acknowledgement rows preserved",
      db.policy_acknowledgements.count_documents({"policy_id": "pol-global-1"}) == 3)

# ---- Test 12: department change recalculates applicability, keeps history
mover = db.users.find_one({"username": "mover"})["employee_id"]
db.employees.update_one({"id": mover}, {"$set": {"department": "Product"}})
db.settings.update_one({"_id": "policy_compliance_epoch"}, {"$inc": {"epoch": 1}}, upsert=True)
sm = status(login("mover"))
check("T12 department change surfaces only newly applicable unacknowledged policies",
      {p["policy_id"] for p in sm["pending"]} == {"pol-product", "pol-global-1"}, json.dumps(sm)[:220])
check("T12 old department acknowledgements kept",
      db.policy_acknowledgements.count_documents({"employee_id": mover}) == 3)

# ---- Admin exemption + admin endpoints unaffected
sa = status(admin)
check("Admin reported exempt", sa.get("exempt") is True and sa["pending_count"] == 0, json.dumps(sa)[:120])
check("Admin endpoints reachable",
      all(requests.get(f"{BASE}{p}", headers=admin, timeout=60).status_code == 200
          for p in ["/employees?page=1&limit=2", "/departments", "/settings/api-keys",
                    "/admin/policy-acknowledgements/summary", "/policies"]))

# ---- Security: cannot acknowledge on behalf of another employee
r = requests.post(f"{BASE}/policies/pol-product/acknowledge",
                  json={"employee_id": mover}, headers=h3, timeout=60)
own = db.policy_ack_records.count_documents({"employee_id": mover})
check("Security: ack payload cannot target another employee", own == 0, f"status={r.status_code}")

print()
bad = [n for n, ok, _ in results if not ok]
print(f"{len(results) - len(bad)}/{len(results)} passed")
if bad:
    print("FAILED:", *bad, sep="\n  - ")
sys.exit(1 if bad else 0)
