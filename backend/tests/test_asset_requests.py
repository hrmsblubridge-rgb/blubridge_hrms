# Asset Request module — end-to-end API tests on the LOCAL test DB (TEST_AR_ data, cleaned at the end).
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv('/app/backend/.env')
load_dotenv('/app/frontend/.env')
API = os.environ['REACT_APP_BACKEND_URL'].rstrip('/') + '/api'
DB = MongoClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
assert os.environ['DB_NAME'] == 'test_database'
IST = timezone(timedelta(hours=5, minutes=30))
D = lambda n: (datetime.now(IST) + timedelta(days=n)).strftime('%Y-%m-%d')  # noqa: E731
NOW_T = datetime.now(IST).strftime('%H:%M')


def login(u, p):
    r = requests.post(f"{API}/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def comply_with_policies(headers):
    """When policy-acknowledgement enforcement is on, new employees are (correctly) restricted
    until they acknowledge their applicable policies. Do that through the real employee flow.
    Returns True if the expected 403 restriction was observed first."""
    session = requests.Session()
    session.headers.update(headers)
    st = session.get(f"{API}/policy-compliance/status").json()
    if not st.get("enforcement_enabled") or not st.get("pending_count"):
        return False
    r = session.get(f"{API}/employee/asset-requests")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "POLICY_ACKNOWLEDGEMENT_REQUIRED", r.text
    for p in st["pending"]:
        assert session.post(f"{API}/policies/{p['policy_id']}/view", json={"version_id": p["version_id"]}).status_code == 200
        assert session.post(f"{API}/policies/{p['policy_id']}/acknowledge", json={"version_id": p["version_id"]}).status_code == 200
    assert session.get(f"{API}/policy-compliance/status").json()["pending_count"] == 0
    return True


@pytest.fixture(scope="module")
def ctx():
    # Remove residue of an earlier aborted run (synthetic TEST_AR accounts only).
    stale = [u["employee_id"] for u in DB.users.find({"username": {"$regex": "^test_ar_emp"}}, {"employee_id": 1})]
    DB.users.delete_many({"username": {"$regex": "^test_ar_emp"}})
    DB.employees.delete_many({"id": {"$in": stale}, "full_name": {"$regex": "^TEST_AR"}})
    emps = []
    for i in (1, 2):
        eid = f"TEST_AR_emp{i}_{uuid.uuid4().hex[:5]}"
        DB.employees.insert_one({"id": eid, "full_name": f"TEST_AR Employee {i}", "custom_employee_id": f"TEST_AR_00{i}",
                                 "employee_status": "Active", "is_deleted": False, "department": "Research", "team": "TEST_AR Team"})
        DB.users.insert_one({"id": str(uuid.uuid4()), "username": f"test_ar_emp{i}", "password_hash": hashlib.sha256(b"pass123").hexdigest(),
                             "name": f"TEST_AR Employee {i}", "role": "employee", "employee_id": eid, "is_active": True,
                             "onboarding_status": "completed", "is_first_login": False})
        emps.append(eid)
    c = {"emps": emps, "e1": login("test_ar_emp1", "pass123"), "e2": login("test_ar_emp2", "pass123"),
         "hr": login("admin", "pass123"), "sys": login("sysadmin", "pass123"), "off": login("offadmin", "pass123")}
    c["ack_gate_seen"] = {k: comply_with_policies(c[k]) for k in ("e1", "e2")}
    yield c
    DB.policy_ack_records.delete_many({"employee_id": {"$in": emps}})
    DB.policy_views.delete_many({"employee_id": {"$in": emps}})
    rids = [r["request_id"] for r in DB.asset_requests.find({"employee_id": {"$in": emps}}, {"request_id": 1})]
    aids = [a["asset_id"] for a in DB.it_assets.find({"remarks": "TEST_AR"}, {"asset_id": 1})]
    DB.asset_request_history.delete_many({"request_id": {"$in": rids}})
    DB.asset_requests.delete_many({"employee_id": {"$in": emps}})
    DB.it_asset_history.delete_many({"asset_id": {"$in": aids}})
    DB.it_asset_assignments.delete_many({"asset_id": {"$in": aids}})
    DB.it_assets.delete_many({"asset_id": {"$in": aids}})
    DB.audit_logs.delete_many({"resource_id": {"$in": rids + aids}})
    DB.notifications.delete_many({"$or": [{"message": {"$regex": "|".join(rids) or "^$"}}, {"message": {"$regex": "TEST_AR"}}]})
    DB.users.delete_many({"employee_id": {"$in": emps}})
    DB.employees.delete_many({"id": {"$in": emps}})


def mk_asset(c, cat="Laptop", **kw):
    r = requests.post(f"{API}/it/assets", headers=c["hr"], json={"category": cat, "brand": "Dell", "model": "Latitude 5440",
                      "status": "Available", "remarks": "TEST_AR", **kw})
    assert r.status_code == 200, r.text
    return r.json()["asset_id"]


def new_req(c, who="e1", **kw):
    body = {"mode": "type", "asset_type": "Laptop", "from_date": D(1), "to_date": D(5), "reason": "Work from home", **kw}
    return requests.post(f"{API}/employee/asset-requests", headers=c[who], json=body)


def test_type_request_without_inventory_edit_cancel(ctx):
    r = new_req(ctx)
    assert r.status_code == 200, r.text
    req = r.json()
    assert req["status"] == "Pending" and req["request_id"].startswith("AR-") and req["requested"]["asset_id"] is None
    bad = new_req(ctx, from_date=D(5), to_date=D(1))
    assert bad.status_code == 400
    e = requests.put(f"{API}/employee/asset-requests/{req['id']}", headers=ctx["e1"],
                     json={"mode": "type", "asset_type": "Laptop", "from_date": D(2), "to_date": D(8), "reason": "Longer"})
    assert e.status_code == 200 and e.json()["request_id"] == req["request_id"] and e.json()["to_date"] == D(8)
    assert e.json()["original_request"]["to_date"] == D(5)
    # other employee cannot see it
    assert requests.get(f"{API}/employee/asset-requests/{req['id']}", headers=ctx["e2"]).status_code == 404
    assert requests.get(f"{API}/asset-requests", headers=ctx["e1"]).status_code == 403
    assert requests.get(f"{API}/asset-requests", headers=ctx["off"]).status_code == 403
    x = requests.post(f"{API}/employee/asset-requests/{req['id']}/cancel", headers=ctx["e1"], json={})
    assert x.json()["status"] == "Cancelled"
    assert requests.post(f"{API}/employee/asset-requests/{req['id']}/cancel", headers=ctx["e1"], json={}).status_code == 400


def test_full_lifecycle(ctx):
    req = new_req(ctx).json()
    rid = req["id"]
    # conditional approval (no asset yet) by System Admin
    a = requests.post(f"{API}/asset-requests/{rid}/approve", headers=ctx["sys"], json={"remarks": "ok"})
    assert a.status_code == 200 and a.json()["approval"]["conditional"] is True
    assert requests.post(f"{API}/asset-requests/{rid}/approve", headers=ctx["hr"], json={}).status_code == 400
    h = requests.post(f"{API}/asset-requests/{rid}/handover", headers=ctx["hr"], json={"handover_date": D(0), "handover_time": NOW_T})
    assert h.status_code == 400 and "Link the actual asset" in h.json()["detail"]
    # employee cannot edit/cancel approved
    assert requests.put(f"{API}/employee/asset-requests/{rid}", headers=ctx["e1"], json={"mode": "type", "asset_type": "Laptop",
                        "from_date": D(1), "to_date": D(9), "reason": "x"}).status_code == 400
    assert requests.post(f"{API}/employee/asset-requests/{rid}/cancel", headers=ctx["e1"], json={}).status_code == 400
    # register new laptop through existing IT creation and link it
    reg = requests.post(f"{API}/asset-requests/{rid}/register-asset", headers=ctx["hr"],
                        json={"brand": "Dell", "model": "Latitude 5440", "status": "In Stock", "remarks": "TEST_AR"})
    assert reg.status_code == 200, reg.text
    lap = reg.json()["asset"]["asset_id"]
    assert reg.json()["request"]["status"] == "Approved" and reg.json()["request"]["fulfillment"]["main_asset"]["asset_id"] == lap
    mouse = mk_asset(ctx, "Mouse")
    f = requests.put(f"{API}/asset-requests/{rid}/fulfillment", headers=ctx["hr"], json={"main_asset_id": lap, "items": [
        {"item_type": "accessory", "label": "Charger", "quantity": 1}, {"item_type": "accessory", "label": "Laptop Bag", "quantity": 1},
        {"item_type": "asset", "asset_id": mouse, "label": "Mouse"}]})
    assert f.status_code == 200, f.text
    assert len(f.json()["fulfillment"]["items"]) == 3 and f.json()["requested"]["asset_type"] == "Laptop"
    # handover
    h = requests.post(f"{API}/asset-requests/{rid}/handover", headers=ctx["hr"],
                      json={"handover_date": D(0), "handover_time": NOW_T, "asset_condition": "Good"})
    assert h.status_code == 200, h.text
    assert h.json()["status"] == "Handed Over"
    assert requests.post(f"{API}/asset-requests/{rid}/handover", headers=ctx["hr"], json={"handover_date": D(0), "handover_time": NOW_T}).status_code == 400
    la = DB.it_assets.find_one({"asset_id": lap})
    assert la["status"] == "Temporarily Assigned" and la["assigned_to"] is None and la["temp_custody"]["request_id"] == req["request_id"]
    # another employee cannot get that laptop now, and IT Management cannot assign it while checked out
    r2 = new_req(ctx, "e2", mode="existing", asset_id=lap)
    assert r2.status_code == 400
    assert requests.post(f"{API}/it/assets/{lap}/assign", headers=ctx["hr"], json={"employee_id": ctx["emps"][1]}).status_code == 400
    # extension 1 approved, extension 2 rejected
    approved_to = h.json()["approved_to_date"]
    ex = requests.post(f"{API}/employee/asset-requests/{rid}/extension", headers=ctx["e1"], json={"requested_to_date": D(10), "reason": "More work"})
    assert ex.status_code == 200 and ex.json()["extension_status"] == "Pending" and ex.json()["approved_to_date"] == approved_to
    assert ex.json()["status"] == "Handed Over"
    dup = requests.post(f"{API}/employee/asset-requests/{rid}/extension", headers=ctx["e1"], json={"requested_to_date": D(12), "reason": "x"})
    assert dup.status_code == 400
    q = requests.get(f"{API}/asset-requests", headers=ctx["hr"], params={"queue": "pending_extensions"}).json()
    assert any(i["id"] == rid for i in q["items"])
    ea = requests.post(f"{API}/asset-requests/{rid}/extensions/1/approve", headers=ctx["hr"], json={"remarks": "fine"})
    assert ea.status_code == 200 and ea.json()["approved_to_date"] == D(10) and ea.json()["extension_status"] == "Approved"
    ex2 = requests.post(f"{API}/employee/asset-requests/{rid}/extension", headers=ctx["e1"], json={"requested_to_date": D(15), "reason": "Again"})
    assert ex2.status_code == 200
    rj = requests.post(f"{API}/asset-requests/{rid}/extensions/2/reject", headers=ctx["hr"], json={"reason": "Needed elsewhere"})
    assert rj.status_code == 200 and rj.json()["approved_to_date"] == D(10) and rj.json()["extension_status"] == "Rejected"
    exts = rj.json()["extensions"]
    assert [e["status"] for e in exts] == ["Approved", "Rejected"] and rj.json()["request_id"] == req["request_id"]
    assert rj.json()["approvals"][0]["type"] == "initial"
    # return with missing bag
    bag = next(i for i in rj.json()["fulfillment"]["items"] if i["label"] == "Laptop Bag")
    rt = requests.post(f"{API}/asset-requests/{rid}/return", headers=ctx["hr"], json={
        "return_date": D(0), "return_time": NOW_T, "asset_condition": "Good", "items": [{"item_id": bag["id"], "outcome": "Missing"}]})
    assert rt.status_code == 200, rt.text
    assert rt.json()["status"] == "Returned" and rt.json()["return"]["discrepancies"][0]["item"] == "Laptop Bag"
    assert next(i for i in rt.json()["fulfillment"]["items"] if i["label"] == "Laptop Bag")["status"] == "Missing"
    la = DB.it_assets.find_one({"asset_id": lap})
    assert la["status"] in ("In Stock", "Available") and la.get("temp_custody") is None
    assert DB.it_assets.find_one({"asset_id": mouse})["status"] == "Available"
    assert requests.post(f"{API}/employee/asset-requests/{rid}/extension", headers=ctx["e1"],
                         json={"requested_to_date": D(20), "reason": "x"}).status_code == 400
    det = requests.get(f"{API}/asset-requests/{rid}", headers=ctx["hr"]).json()
    acts = [x["action"] for x in det["history"]]
    for need in ("Request Created", "Request Approved (conditional — asset to be linked before handover)", "New Asset Registered",
                 "Accessory Added", "Handover Recorded", "Extension Requested", "Extension Approved", "Extension Rejected",
                 "Asset Returned", "Missing Accessory Recorded"):
        assert need in acts, need


def test_own_asset_take_home_and_conflicts(ctx):
    own = mk_asset(ctx, assign_employee_id=ctx["emps"][0])
    shared = mk_asset(ctx)
    r = new_req(ctx, mode="existing", asset_id=own).json()
    assert r["requested"]["asset_id"] == own and r["fulfillment"]["main_asset"]["asset_id"] == own
    requests.put(f"{API}/asset-requests/{r['id']}/fulfillment", headers=ctx["hr"], json={"main_asset_id": own, "items": []})
    assert requests.post(f"{API}/asset-requests/{r['id']}/approve", headers=ctx["hr"], json={}).status_code == 200
    h = requests.post(f"{API}/asset-requests/{r['id']}/handover", headers=ctx["hr"], json={"handover_date": D(0), "handover_time": NOW_T})
    assert h.status_code == 200
    a = DB.it_assets.find_one({"asset_id": own})
    assert a["assigned_to"]["employee_id"] == ctx["emps"][0] and a["status"] == "Assigned"
    assert DB.it_asset_assignments.count_documents({"asset_id": own}) == 1  # no second permanent assignment
    # another employee cannot request someone else's assigned asset
    assert new_req(ctx, "e2", mode="existing", asset_id=own).status_code == 400
    # shared asset: two approved overlapping reservations are blocked
    r1 = new_req(ctx, mode="existing", asset_id=shared).json()
    r2 = new_req(ctx, "e2", mode="existing", asset_id=shared).json()
    for x in (r1, r2):
        requests.put(f"{API}/asset-requests/{x['id']}/fulfillment", headers=ctx["hr"], json={"main_asset_id": shared, "items": []})
    assert requests.post(f"{API}/asset-requests/{r1['id']}/approve", headers=ctx["hr"], json={}).status_code == 200
    c = requests.post(f"{API}/asset-requests/{r2['id']}/approve", headers=ctx["hr"], json={})
    assert c.status_code == 409 and r1["request_id"] in c.json()["detail"]
    # reject requires reason
    assert requests.post(f"{API}/asset-requests/{r2['id']}/reject", headers=ctx["hr"], json={}).status_code == 400
    assert requests.post(f"{API}/asset-requests/{r2['id']}/reject", headers=ctx["hr"], json={"reason": "Clash"}).json()["status"] == "Rejected"
    # changing the asset after a full approval requires re-approval
    other = mk_asset(ctx)
    ch = requests.put(f"{API}/asset-requests/{r1['id']}/fulfillment", headers=ctx["hr"], json={"main_asset_id": other, "items": []})
    assert ch.json()["status"] == "Pending" and len(ch.json()["approvals"]) == 1
    # date change after approval cannot extend
    requests.post(f"{API}/asset-requests/{r1['id']}/approve", headers=ctx["hr"], json={})
    assert requests.put(f"{API}/asset-requests/{r1['id']}/dates", headers=ctx["hr"],
                        json={"from_date": D(1), "to_date": D(30), "reason": "x"}).status_code == 400
    ok = requests.put(f"{API}/asset-requests/{r1['id']}/dates", headers=ctx["hr"], json={"from_date": D(1), "to_date": D(3), "reason": "Shorter"})
    assert ok.status_code == 200 and ok.json()["approved_to_date"] == D(3) and ok.json()["original_request"]["to_date"] == D(5)


def test_reminders(ctx):
    a = mk_asset(ctx)
    r = new_req(ctx, mode="existing", asset_id=a).json()
    assert requests.post(f"{API}/asset-requests/{r['id']}/approve", headers=ctx["hr"], json={}).status_code == 200
    assert requests.post(f"{API}/asset-requests/{r['id']}/handover", headers=ctx["hr"],
                         json={"handover_date": D(0), "handover_time": NOW_T}).status_code == 200
    uid = DB.users.find_one({"employee_id": ctx["emps"][0]})["id"]
    run = lambda: requests.post(f"{API}/asset-requests/reminders/run", headers=ctx["hr"]).json()  # noqa: E731
    assert requests.post(f"{API}/asset-requests/reminders/run", headers=ctx["e1"]).status_code == 403
    DB.asset_requests.update_one({"id": r["id"]}, {"$set": {"approved_to_date": D(1)}})
    assert run()["due_soon"] >= 1 and run()["due_soon"] == 0
    assert DB.notifications.count_documents({"user_id": uid, "title": "Asset due back tomorrow", "message": {"$regex": r["request_id"]}}) == 1
    DB.asset_requests.update_one({"id": r["id"]}, {"$set": {"approved_to_date": D(-1)}})
    s1 = run()
    assert s1["overdue"] >= 1 and s1["admin_overdue"] >= 1
    assert run() == {"due_soon": 0, "overdue": 0, "admin_overdue": 0}
    assert DB.notifications.count_documents({"user_id": uid, "title": "Asset return overdue", "message": {"$regex": r["request_id"]}}) == 1
    assert DB.notifications.count_documents({"title": "Asset request overdue", "message": {"$regex": r["request_id"]}}) >= 1
    # next day: employee reminded again, managers not
    DB.asset_requests.update_one({"id": r["id"]}, {"$set": {"reminders.overdue_last": D(-1)}})
    s2 = run()
    assert s2["overdue"] == 1 and s2["admin_overdue"] == 0
    emp_view = requests.get(f"{API}/employee/asset-requests", headers=ctx["e1"]).json()
    assert next(x for x in emp_view if x["id"] == r["id"])["overdue"] is True
