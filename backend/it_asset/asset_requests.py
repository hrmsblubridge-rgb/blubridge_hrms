"""Asset Request — employees request company assets for a period (additive module).

Reuses it_assets / it_asset_history / it_asset_categories / accessory config / it_components.
New collections only: asset_requests, asset_request_history, asset_request_counters.
Permanent assignments (it_assets.assigned_to) are never created or removed here;
shared assets get a temporary custody record (it_assets.temp_custody) at handover.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, HTTPException, Body
from pymongo import ReturnDocument

ELIGIBLE = {"Available", "In Stock", "Received", "Returned"}
RESERVING = ["Approved", "Handed Over"]
STATUSES = ["Pending", "Approved", "Rejected", "Handed Over", "Returned", "Cancelled"]
CONDITIONS = ["New", "Good", "Fair", "Poor", "Damaged"]


def register(api_router, deps: dict):
    db = deps["db"]
    get_current_user = deps["get_current_user"]
    log_audit = deps["log_audit"]
    get_ist_now = deps["get_ist_now"]
    MANAGERS = deps["MANAGER_ROLES"]
    svc = deps["it_services"]

    # ---------------- helpers ----------------
    def _now():
        return datetime.now(timezone.utc).isoformat()

    def _today():
        return get_ist_now().strftime("%Y-%m-%d")

    def _by(user):
        return user.get("name") or user.get("username")

    def _require_manager(user):
        if user.get("role") not in MANAGERS:
            raise HTTPException(status_code=403, detail="Asset Request management is restricted to HR and System Admin.")

    def _date(v, label):
        try:
            return datetime.strptime(str(v or "")[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail=f"{label} is required and must be a valid date.")

    def _period(frm, to):
        frm, to = _date(frm, "From Date"), _date(to, "To Date")
        if to < frm:
            raise HTTPException(status_code=400, detail="To Date must be on or after From Date.")
        return frm, to

    def _reason(v, label="Reason"):
        v = (v or "").strip()
        if not v:
            raise HTTPException(status_code=400, detail=f"{label} is required.")
        return v[:1000]

    async def _hist(req, action, user, old=None, new=None, remarks=None):
        await db.asset_request_history.insert_one({
            "id": str(uuid.uuid4()), "request_id": req["request_id"], "request_uuid": req["id"],
            "action": action, "old": old, "new": new, "remarks": remarks,
            "by_user_id": user.get("id"), "by_name": _by(user), "by_role": user.get("role"), "at": _now()})

    async def _next_id():
        c = await db.asset_request_counters.find_one_and_update(
            {"_id": "asset_request"}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
        return f"AR-{c['seq']:04d}"

    async def _categories():
        await svc["ensure_categories"]()
        return [c["name"] async for c in db.it_asset_categories.find({"is_active": {"$ne": False}}, {"name": 1}).sort("name", 1)]

    async def _asset(asset_id):
        a = await db.it_assets.find_one({"asset_id": asset_id, "is_deleted": {"$ne": True}}, {"_id": 0})
        if not a:
            raise HTTPException(status_code=400, detail=f"Asset {asset_id} was not found in IT Management.")
        return a

    def _view(a):
        return {k: a.get(k) for k in ("asset_id", "name", "category", "brand", "model", "serial_number", "status", "condition")}

    def _usable(a, employee_id, request_id=None):
        """True when the employee already holds it permanently; raises if it cannot be issued."""
        own = (a.get("assigned_to") or {}).get("employee_id") == employee_id
        if a.get("assigned_to") and not own:
            raise HTTPException(status_code=400, detail=f"Asset {a['asset_id']} is assigned to another employee.")
        tc = a.get("temp_custody")
        if tc and tc.get("request_id") != request_id:
            raise HTTPException(status_code=400, detail=f"Asset {a['asset_id']} is currently checked out on {tc.get('request_id')}.")
        if not own and not tc and a.get("status") not in ELIGIBLE:
            raise HTTPException(status_code=400, detail=f"Asset {a['asset_id']} is '{a.get('status')}' and cannot be issued.")
        return own

    def _asset_ids(req):
        f = req.get("fulfillment") or {}
        ids = [((f.get("main_asset") or {}).get("asset_id"))]
        ids += [i.get("asset_id") for i in f.get("items") or [] if i.get("item_type") == "asset" and not i.get("returned_early")]
        return [i for i in ids if i]

    async def _conflicts(ids, frm, to, exclude_id):
        if not ids:
            return []
        q = {"id": {"$ne": exclude_id}, "status": {"$in": RESERVING},
             "approved_from": {"$lte": to}, "approved_to_date": {"$gte": frm},
             "$or": [{"fulfillment.main_asset.asset_id": {"$in": ids}},
                     {"fulfillment.items": {"$elemMatch": {"asset_id": {"$in": ids}}}}]}
        return [{"request_id": r["request_id"], "employee_name": (r.get("employee") or {}).get("full_name"),
                 "approved_from": r.get("approved_from"), "approved_to_date": r.get("approved_to_date"), "status": r["status"]}
                async for r in db.asset_requests.find(q, {"_id": 0})]

    async def _no_conflicts(ids, frm, to, exclude_id):
        c = await _conflicts(ids, frm, to, exclude_id)
        if c:
            txt = "; ".join(f"{x['request_id']} ({x['employee_name']}, {x['approved_from']} to {x['approved_to_date']})" for x in c)
            raise HTTPException(status_code=409, detail=f"Conflicts with an approved reservation: {txt}. Resolve it before continuing.")

    def _flags(r):
        today = _today()
        r = {k: v for k, v in r.items() if k != "_id"}
        r["overdue"] = r.get("status") == "Handed Over" and (r.get("approved_to_date") or "9999") < today
        r["awaiting_handover"] = r.get("status") == "Approved"
        r["awaiting_return"] = r.get("status") == "Handed Over"
        r["extension_pending"] = r.get("extension_status") == "Pending"
        return r

    async def _get(rid, employee_id=None):
        q = {"id": rid}
        if employee_id:
            q["employee_id"] = employee_id
        r = await db.asset_requests.find_one(q, {"_id": 0})
        if not r:
            raise HTTPException(status_code=404, detail="Asset request not found.")
        return r

    async def _transition(r, expect: dict, update: dict):
        """Atomic, optimistic update — prevents double approvals/handovers/returns."""
        q = {"id": r["id"], "rev": r.get("rev", 0), **expect}
        update.setdefault("$set", {})["updated_at"] = _now()
        update["$inc"] = {"rev": 1}
        doc = await db.asset_requests.find_one_and_update(q, update, return_document=ReturnDocument.AFTER, projection={"_id": 0})
        if not doc:
            raise HTTPException(status_code=409, detail="This request was just changed by someone else. Refresh and try again.")
        return doc

    async def _me(user):
        emp = await db.employees.find_one({"id": user.get("employee_id"), "is_deleted": {"$ne": True}}, {"_id": 0})
        if not emp:
            raise HTTPException(status_code=403, detail="Your login is not linked to an employee record.")
        return emp

    async def _asset_hist(asset_id, action, user, note, req):
        await svc["history"](asset_id, action, user, note, {"asset_request_id": req["request_id"], "employee_id": req["employee_id"]})

    async def _validated_request_body(payload, emp, request_id=None):
        frm, to = _period(payload.get("from_date"), payload.get("to_date"))
        if frm < _today():
            raise HTTPException(status_code=400, detail="From Date cannot be in the past.")
        reason = _reason(payload.get("reason"))
        mode = payload.get("mode") or ("existing" if payload.get("asset_id") else "type")
        if mode == "existing":
            a = await _asset((payload.get("asset_id") or "").strip())
            _usable(a, emp["id"], request_id)
            await _no_conflicts([a["asset_id"]], frm, to, request_id)
            own = (a.get("assigned_to") or {}).get("employee_id") == emp["id"]
            requested = {"mode": "existing", "asset_type": a.get("category"), "asset_id": a["asset_id"],
                         "_main": {**_view(a), "custody_type": "take_home" if own else "temporary"},
                         "asset_label": " ".join(x for x in (a.get("brand"), a.get("model") or a.get("name")) if x) or a["asset_id"]}
        else:
            t = (payload.get("asset_type") or "").strip()
            if t not in await _categories():
                raise HTTPException(status_code=400, detail="Select a valid Asset Type.")
            requested = {"mode": "type", "asset_type": t, "asset_id": None, "asset_label": t}
        return {"requested": requested, "from_date": frm, "to_date": to, "reason": reason}

    # ================= EMPLOYEE =================
    @api_router.get("/employee/asset-requests/options")
    async def ar_options(current_user: dict = Depends(get_current_user)):
        emp = await _me(current_user)
        types = await _categories()
        q = {"is_deleted": {"$ne": True}, "$or": [
            {"assigned_to.employee_id": emp["id"]},
            {"assigned_to": None, "temp_custody": {"$in": [None]}, "status": {"$in": list(ELIGIBLE)}}]}
        assets, avail = [], {}
        async for a in db.it_assets.find(q, {"_id": 0}).sort("asset_id", 1).limit(500):
            own = (a.get("assigned_to") or {}).get("employee_id") == emp["id"]
            assets.append({**_view(a), "availability": "Assigned to you" if own else "Available"})
            if not own:
                avail[a.get("category")] = avail.get(a.get("category"), 0) + 1
        return {"asset_types": types, "assets": assets, "available_by_type": avail}

    @api_router.get("/employee/asset-requests")
    async def ar_my_list(current_user: dict = Depends(get_current_user)):
        emp = await _me(current_user)
        return [_flags(r) async for r in db.asset_requests.find({"employee_id": emp["id"]}, {"_id": 0}).sort("created_at", -1)]

    @api_router.get("/employee/asset-requests/{rid}")
    async def ar_my_detail(rid: str, current_user: dict = Depends(get_current_user)):
        emp = await _me(current_user)
        r = await _get(rid, emp["id"])
        hist = [h async for h in db.asset_request_history.find({"request_uuid": rid}, {"_id": 0}).sort("at", 1)]
        return {"request": _flags(r), "history": hist}

    @api_router.post("/employee/asset-requests")
    async def ar_create(payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        emp = await _me(current_user)
        if (emp.get("employee_status") or "Active") != "Active":
            raise HTTPException(status_code=400, detail="Only active employees can raise asset requests.")
        body = await _validated_request_body(payload, emp)
        main = body["requested"].pop("_main", None)
        doc = {
            "id": str(uuid.uuid4()), "request_id": await _next_id(), "employee_id": emp["id"],
            "employee": {"full_name": emp.get("full_name"), "emp_code": emp.get("custom_employee_id") or emp.get("emp_id"),
                         "department": emp.get("department"), "team": emp.get("team"), "designation": emp.get("designation")},
            **body, "original_request": {**body, "requested_at": _now()},
            "status": "Pending", "extension_status": "Not Requested", "extensions": [], "approvals": [],
            "fulfillment": {"main_asset": main, "items": [], "remarks": None},
            "approved_from": None, "approved_to_date": None, "approval": None, "handover": None, "return": None,
            "rev": 0, "created_at": _now(), "updated_at": _now(), "created_by": current_user.get("id"),
        }
        await db.asset_requests.insert_one(dict(doc))
        await _hist(doc, "Request Created", current_user, new=body)
        await _hist(doc, "Specific Asset Requested" if body["requested"]["asset_id"] else "Asset Type Requested",
                    current_user, new=body["requested"])
        await log_audit(current_user["id"], "asset_request_created", "asset_request", doc["request_id"])
        doc.pop("_id", None)
        return _flags(doc)

    @api_router.put("/employee/asset-requests/{rid}")
    async def ar_edit(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        emp = await _me(current_user)
        r = await _get(rid, emp["id"])
        if r["status"] != "Pending":
            raise HTTPException(status_code=400, detail="Only Pending requests can be edited. Request an extension instead.")
        body = await _validated_request_body(payload, emp, r["id"])
        main = body["requested"].pop("_main", None)
        old = {k: r.get(k) for k in body}
        upd = dict(body)
        cur_main = ((r.get("fulfillment") or {}).get("main_asset") or {}).get("asset_id")
        if cur_main is None or cur_main == r["requested"].get("asset_id"):
            upd["fulfillment.main_asset"] = main  # keep IT's own pick, else follow the employee's selection
        doc = await _transition(r, {"status": "Pending"}, {"$set": upd})
        await _hist(doc, "Pending Request Edited", current_user, old=old, new=body)
        return _flags(doc)

    @api_router.post("/employee/asset-requests/{rid}/cancel")
    async def ar_cancel(rid: str, payload: dict = Body(default={}), current_user: dict = Depends(get_current_user)):
        emp = await _me(current_user)
        r = await _get(rid, emp["id"])
        if r["status"] != "Pending":
            raise HTTPException(status_code=400, detail="Only Pending requests can be cancelled.")
        doc = await _transition(r, {"status": "Pending"}, {"$set": {
            "status": "Cancelled", "cancelled_at": _now(), "cancel_reason": (payload or {}).get("reason")}})
        await _hist(doc, "Pending Request Cancelled", current_user, old="Pending", new="Cancelled", remarks=(payload or {}).get("reason"))
        return _flags(doc)

    @api_router.post("/employee/asset-requests/{rid}/extension")
    async def ar_extension(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        emp = await _me(current_user)
        r = await _get(rid, emp["id"])
        if r["status"] not in RESERVING:
            raise HTTPException(status_code=400, detail="Extensions can be requested only for Approved or Handed Over requests.")
        if r.get("extension_status") == "Pending":
            raise HTTPException(status_code=400, detail="An extension request is already pending for this request.")
        new_to = _date(payload.get("requested_to_date"), "Requested New Return Date")
        if new_to <= r["approved_to_date"]:
            raise HTTPException(status_code=400, detail=f"Requested return date must be after the approved return date ({r['approved_to_date']}).")
        ext = {"seq": len(r.get("extensions") or []) + 1, "previous_to_date": r["approved_to_date"], "requested_to_date": new_to,
               "reason": _reason(payload.get("reason")), "status": "Pending", "requested_by": _by(current_user),
               "requested_at": _now(), "reviewed_by": None, "reviewed_at": None, "remarks": None, "approved_to_date": None}
        doc = await _transition(r, {"status": r["status"], "extension_status": {"$ne": "Pending"}},
                                {"$set": {"extension_status": "Pending"}, "$push": {"extensions": ext}})
        await _hist(doc, "Extension Requested", current_user, old=r["approved_to_date"], new=new_to, remarks=ext["reason"])
        return _flags(doc)

    # ================= ADMIN / IT =================
    @api_router.get("/asset-requests")
    async def ar_list(status: Optional[str] = None, queue: Optional[str] = None, team: Optional[str] = None,
                      asset_type: Optional[str] = None, search: Optional[str] = None,
                      period_from: Optional[str] = None, period_to: Optional[str] = None,
                      page: int = 1, page_size: int = 25, current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        today = _today()
        q: dict = {}
        if status and status != "All":
            q["status"] = status
        if team and team != "All":
            q["employee.team"] = team
        if asset_type and asset_type != "All":
            q["requested.asset_type"] = asset_type
        if period_from:
            q["to_date"] = {"$gte": period_from}
        if period_to:
            q["from_date"] = {"$lte": period_to}
        queues = {"pending_approvals": {"status": "Pending"}, "pending_extensions": {"extension_status": "Pending"},
                  "awaiting_handover": {"status": "Approved"},
                  "overdue": {"status": "Handed Over", "approved_to_date": {"$lt": today}}}
        if queue in queues:
            q.update(queues[queue])
        if search:
            rx = {"$regex": re.escape(search.strip()), "$options": "i"}
            q["$or"] = [{"request_id": rx}, {"employee.full_name": rx}, {"employee.emp_code": rx},
                        {"requested.asset_type": rx}, {"fulfillment.main_asset.asset_id": rx}]
        total = await db.asset_requests.count_documents(q)
        page, page_size = max(1, page), min(max(1, page_size), 100)
        items = [_flags(r) async for r in db.asset_requests.find(q, {"_id": 0}).sort("created_at", -1)
                 .skip((page - 1) * page_size).limit(page_size)]
        counts = {k: await db.asset_requests.count_documents(v) for k, v in queues.items()}
        teams = sorted(t for t in await db.asset_requests.distinct("employee.team") if t)
        return {"items": items, "total": total, "page": page, "page_size": page_size, "counts": counts,
                "teams": teams, "asset_types": await _categories()}

    @api_router.get("/asset-requests/{rid}")
    async def ar_detail(rid: str, current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        hist = [h async for h in db.asset_request_history.find({"request_uuid": rid}, {"_id": 0}).sort("at", 1)]
        main = (r.get("fulfillment") or {}).get("main_asset")
        comps = []
        if main:
            comps = [c async for c in db.it_components.find(
                {"parent_asset_id": main["asset_id"], "is_deleted": {"$ne": True}},
                {"_id": 0, "component_id": 1, "type": 1, "brand": 1, "model": 1, "capacity": 1, "serial_number": 1})]
        emp = await db.employees.find_one({"id": r["employee_id"]}, {"_id": 0, "employee_status": 1})
        return {"request": _flags(r), "history": hist, "components": comps,
                "employee_status": (emp or {}).get("employee_status")}

    @api_router.get("/asset-requests/{rid}/asset-options")
    async def ar_asset_options(rid: str, category: Optional[str] = None, current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        cat = category or r["requested"]["asset_type"]
        q = {"is_deleted": {"$ne": True}, "$or": [
            {"assigned_to.employee_id": r["employee_id"]}, {"temp_custody.request_id": r["request_id"]},
            {"assigned_to": None, "temp_custody": {"$in": [None]}, "status": {"$in": list(ELIGIBLE)}}]}
        if cat and cat != "All":
            q["category"] = cat
        frm, to = r.get("approved_from") or r["from_date"], r.get("approved_to_date") or r["to_date"]
        out = []
        async for a in db.it_assets.find(q, {"_id": 0}).sort("asset_id", 1).limit(300):
            c = await _conflicts([a["asset_id"]], frm, to, r["id"])
            own = (a.get("assigned_to") or {}).get("employee_id") == r["employee_id"]
            out.append({**_view(a), "availability": "Assigned to this employee" if own else "Available", "conflicts": c})
        accessories = await svc["accessories_for_category"](r["requested"]["asset_type"])
        return {"assets": out, "accessories": accessories, "categories": await _categories()}

    async def _clean_items(items, r, main_id):
        out, seen = [], set()
        for it in items or []:
            t = it.get("item_type")
            if t == "asset":
                aid = (it.get("asset_id") or "").strip()
                if not aid or aid == main_id or aid in seen:
                    raise HTTPException(status_code=400, detail=f"Accessory asset {aid or '(blank)'} is invalid or listed twice.")
                a = await _asset(aid)
                _usable(a, r["employee_id"], r["request_id"])
                seen.add(aid)
                out.append({"id": it.get("id") or str(uuid.uuid4()), "item_type": "asset", "asset_id": aid,
                            "label": it.get("label") or a.get("category"), "description": _view(a), "quantity": 1,
                            "note": (it.get("note") or None)})
            elif t == "accessory":
                label = (it.get("label") or "").strip()
                qty = int(it.get("quantity") or 1)
                if not label or qty < 1:
                    raise HTTPException(status_code=400, detail="Each accessory needs a name and a quantity of at least 1.")
                out.append({"id": it.get("id") or str(uuid.uuid4()), "item_type": "accessory", "asset_id": None,
                            "label": label, "quantity": qty, "note": (it.get("note") or None)})
            else:
                raise HTTPException(status_code=400, detail="Invalid supplied item type.")
        return out

    def _item_key(i):
        return f"{i['item_type']}:{i.get('asset_id') or i['label']}"

    async def _apply_fulfillment(r, user, main_id, items, remarks, note_action=None):
        if r["status"] not in ("Pending", "Approved"):
            raise HTTPException(status_code=400, detail="Fulfilment can be changed only before handover. Use the custody change workflow after handover.")
        old_main = (r.get("fulfillment") or {}).get("main_asset")
        main = old_main
        if main_id != ((old_main or {}).get("asset_id")):
            if main_id:
                a = await _asset(main_id)
                own = _usable(a, r["employee_id"], r["request_id"])
                main = {**_view(a), "custody_type": "take_home" if own else "temporary"}
            else:
                main = None
        new_items = await _clean_items(items, r, (main or {}).get("asset_id"))
        frm, to = r.get("approved_from") or r["from_date"], r.get("approved_to_date") or r["to_date"]
        ids = [x for x in [(main or {}).get("asset_id")] + [i["asset_id"] for i in new_items if i["asset_id"]] if x]
        await _no_conflicts(ids, frm, to, r["id"])
        upd = {"fulfillment.main_asset": main, "fulfillment.items": new_items, "fulfillment.remarks": remarks}
        changed = (old_main or {}).get("asset_id") != (main or {}).get("asset_id")
        linking_conditional = (r.get("approval") or {}).get("conditional") and not old_main
        reapprove = r["status"] == "Approved" and changed and not linking_conditional
        if reapprove:
            upd.update({"status": "Pending", "approval": None, "approved_from": None, "approved_to_date": None})
        doc = await _transition(r, {"status": r["status"]}, {"$set": upd})
        if (old_main or {}).get("asset_id") != (main or {}).get("asset_id"):
            await _hist(doc, note_action or ("Specific Asset Assigned" if main else "Asset Unlinked"), user,
                        old=old_main, new=main)
        old_keys = {_item_key(i): i for i in (r.get("fulfillment") or {}).get("items") or []}
        new_keys = {_item_key(i): i for i in new_items}
        for k in new_keys.keys() - old_keys.keys():
            await _hist(doc, "Accessory Added", user, new=new_keys[k])
        for k in old_keys.keys() - new_keys.keys():
            await _hist(doc, "Accessory Removed", user, old=old_keys[k])
        for k in new_keys.keys() & old_keys.keys():
            if (new_keys[k]["quantity"], new_keys[k]["note"]) != (old_keys[k]["quantity"], old_keys[k]["note"]):
                await _hist(doc, "Accessory Updated", user, old=old_keys[k], new=new_keys[k])
        if remarks != (r.get("fulfillment") or {}).get("remarks"):
            await _hist(doc, "Fulfilment Remarks Updated", user, old=(r.get("fulfillment") or {}).get("remarks"), new=remarks)
        if reapprove:
            await _hist(doc, "Re-approval Required", user, old="Approved", new="Pending",
                        remarks="The approved asset changed, so the request needs approval again.")
        return doc

    @api_router.put("/asset-requests/{rid}/fulfillment")
    async def ar_fulfillment(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        doc = await _apply_fulfillment(r, current_user, (payload.get("main_asset_id") or "").strip() or None,
                                       payload.get("items") or [], (payload.get("remarks") or "").strip() or None)
        return _flags(doc)

    @api_router.post("/asset-requests/{rid}/register-asset")
    async def ar_register_asset(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        """Register a new asset through the existing IT Management creation logic, then link it."""
        _require_manager(current_user)
        r = await _get(rid)
        if r["status"] not in ("Pending", "Approved"):
            raise HTTPException(status_code=400, detail="Assets can be linked only before handover.")
        data = {k: v for k, v in payload.items() if k not in ("assign_employee_id", "link_as", "items", "remarks")}
        data["category"] = data.get("category") or r["requested"]["asset_type"]
        created = await svc["create_asset"](data, current_user)
        await _hist(r, "New Asset Registered", current_user, new=_view(created))
        fil = {**(r.get("fulfillment") or {}), **({"items": payload["items"]} if isinstance(payload.get("items"), list) else {}),
               **({"remarks": payload["remarks"]} if "remarks" in payload else {})}
        if payload.get("link_as") == "item":
            items = (fil.get("items") or []) + [{"item_type": "asset", "asset_id": created["asset_id"], "label": created.get("category")}]
            doc = await _apply_fulfillment(r, current_user, (fil.get("main_asset") or {}).get("asset_id"), items, fil.get("remarks"))
        else:
            doc = await _apply_fulfillment(r, current_user, created["asset_id"], fil.get("items") or [], fil.get("remarks"))
        return {"asset": _view(created), "request": _flags(doc)}

    @api_router.put("/asset-requests/{rid}/dates")
    async def ar_dates(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        reason = _reason(payload.get("reason"), "Reason for the date change")
        frm, to = _period(payload.get("from_date"), payload.get("to_date"))
        if r["status"] == "Pending":
            ids = _asset_ids(r)
            await _no_conflicts(ids, frm, to, r["id"])
            doc = await _transition(r, {"status": "Pending"}, {"$set": {"from_date": frm, "to_date": to}})
            await _hist(doc, "Request Dates Modified", current_user, old={"from": r["from_date"], "to": r["to_date"]},
                        new={"from": frm, "to": to}, remarks=reason)
            return _flags(doc)
        if r["status"] not in RESERVING:
            raise HTTPException(status_code=400, detail="Dates cannot be changed for a closed request.")
        if to > r["approved_to_date"]:
            raise HTTPException(status_code=400, detail="Extending the return date must go through the extension approval workflow.")
        if r["status"] == "Handed Over" and frm != r["approved_from"]:
            raise HTTPException(status_code=400, detail="The From Date cannot change after handover.")
        await _no_conflicts(_asset_ids(r), frm, to, r["id"])
        doc = await _transition(r, {"status": r["status"]}, {"$set": {"approved_from": frm, "approved_to_date": to}})
        await _hist(doc, "Approved Return Date Changed", current_user,
                    old={"from": r["approved_from"], "to": r["approved_to_date"]}, new={"from": frm, "to": to}, remarks=reason)
        return _flags(doc)

    @api_router.post("/asset-requests/{rid}/approve")
    async def ar_approve(rid: str, payload: dict = Body(default={}), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        if r["status"] != "Pending":
            raise HTTPException(status_code=400, detail=f"Only Pending requests can be approved (current: {r['status']}).")
        emp = await db.employees.find_one({"id": r["employee_id"], "is_deleted": {"$ne": True}}, {"_id": 0, "employee_status": 1})
        if not emp or (emp.get("employee_status") or "Active") != "Active":
            raise HTTPException(status_code=400, detail="The employee is not active, so the request cannot be approved.")
        _period(r["from_date"], r["to_date"])
        main = (r.get("fulfillment") or {}).get("main_asset")
        for aid in _asset_ids(r):
            _usable(await _asset(aid), r["employee_id"], r["request_id"])
        await _no_conflicts(_asset_ids(r), r["from_date"], r["to_date"], r["id"])
        approval = {"seq": len(r.get("approvals") or []) + 1, "type": "initial", "conditional": not main,
                    "approved_by": _by(current_user), "approved_at": _now(), "approved_from": r["from_date"],
                    "approved_to_date": r["to_date"], "asset": main, "items": (r.get("fulfillment") or {}).get("items"),
                    "remarks": (payload or {}).get("remarks")}
        doc = await _transition(r, {"status": "Pending"}, {
            "$set": {"status": "Approved", "approval": approval, "approved_from": r["from_date"], "approved_to_date": r["to_date"]},
            "$push": {"approvals": approval}})
        await _hist(doc, "Request Approved" + (" (conditional — asset to be linked before handover)" if not main else ""),
                    current_user, old="Pending", new={"from": r["from_date"], "to": r["to_date"], "asset": (main or {}).get("asset_id")},
                    remarks=approval["remarks"])
        await log_audit(current_user["id"], "asset_request_approved", "asset_request", r["request_id"])
        return _flags(doc)

    @api_router.post("/asset-requests/{rid}/reject")
    async def ar_reject(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        if r["status"] != "Pending":
            raise HTTPException(status_code=400, detail="Only Pending requests can be rejected.")
        reason = _reason(payload.get("reason"), "Rejection reason")
        doc = await _transition(r, {"status": "Pending"}, {"$set": {
            "status": "Rejected", "rejection": {"rejected_by": _by(current_user), "rejected_at": _now(), "reason": reason}}})
        await _hist(doc, "Request Rejected", current_user, old="Pending", new="Rejected", remarks=reason)
        await log_audit(current_user["id"], "asset_request_rejected", "asset_request", r["request_id"])
        return _flags(doc)

    def _stamp(d, t, label):
        d = _date(d, f"{label} Date")
        if not re.match(r"^\d{2}:\d{2}$", str(t or "")):
            raise HTTPException(status_code=400, detail=f"{label} Time is required (HH:MM).")
        if d > _today():
            raise HTTPException(status_code=400, detail=f"{label} Date cannot be in the future.")
        return f"{d} {t}"

    async def _checkout(aid, kind, r, user, condition=None):
        a = await _asset(aid)
        own = _usable(a, r["employee_id"], r["request_id"])
        upd = {"location": f"With employee — {r['request_id']}", "updated_at": _now(),
               "asset_request_prev": {"location": a.get("location"), "status": a.get("status")}}
        if condition:
            upd["condition"] = condition
        if not own:
            upd.update({"status": "Temporarily Assigned", "temp_custody": {
                "request_id": r["request_id"], "employee_id": r["employee_id"], "employee_name": r["employee"]["full_name"],
                "from": _now(), "due_date": r["approved_to_date"]}})
        await db.it_assets.update_one({"asset_id": aid}, {"$set": upd})
        await _asset_hist(aid, "Taken Home" if own else "Temporary Custody", user,
                          f"{kind} handed over to {r['employee']['full_name']} on {r['request_id']} until {r['approved_to_date']}"
                          + (" (permanent assignment unchanged)" if own else " (temporary custody — not a permanent assignment)"), r)
        return {"custody_type": "take_home" if own else "temporary", "previous_location": a.get("location"),
                "previous_status": a.get("status")}

    async def _checkin(aid, outcome, condition, r, user):
        a = await _asset(aid)
        prev = a.get("asset_request_prev") or {}
        temp = (a.get("temp_custody") or {}).get("request_id") == r["request_id"]
        upd = {"location": prev.get("location"), "updated_at": _now(), "asset_request_prev": None}
        if condition:
            upd["condition"] = condition
        if temp:
            upd["temp_custody"] = None
            upd["status"] = {"Missing": "Lost", "Damaged": "Damaged"}.get(outcome) or (
                prev.get("status") if prev.get("status") in ELIGIBLE else "Available")
        elif outcome == "Missing":
            upd["status"] = "Lost"
        if outcome == "Damaged":
            upd["condition"] = "Damaged"
        await db.it_assets.update_one({"asset_id": aid}, {"$set": upd})
        await _asset_hist(aid, {"Missing": "Missing at Return", "Damaged": "Returned Damaged"}.get(outcome, "Returned (Asset Request)"),
                          user, f"{outcome} at return on {r['request_id']} from {r['employee']['full_name']}", r)

    @api_router.post("/asset-requests/{rid}/handover")
    async def ar_handover(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        if r["status"] != "Approved":
            raise HTTPException(status_code=400, detail="Handover can be recorded only for Approved requests that are not yet handed over.")
        main = (r.get("fulfillment") or {}).get("main_asset")
        if not main:
            raise HTTPException(status_code=400, detail="Link the actual asset to this request before recording handover.")
        at = _stamp(payload.get("handover_date"), payload.get("handover_time"), "Handover")
        for aid in _asset_ids(r):
            _usable(await _asset(aid), r["employee_id"], r["request_id"])
        await _no_conflicts(_asset_ids(r), r["approved_from"], r["approved_to_date"], r["id"])
        items = [{**i, "status": "Handed Over"} for i in (r["fulfillment"].get("items") or [])]
        handover = {"at": at, "recorded_at": _now(), "by": _by(current_user),
                    "asset_condition": payload.get("asset_condition"), "accessory_condition": payload.get("accessory_condition"),
                    "remarks": payload.get("remarks"), "main_asset": main, "items": items}
        doc = await _transition(r, {"status": "Approved", "handover": None}, {"$set": {"status": "Handed Over", "handover": handover,
                                                                                    "fulfillment.items": items}})
        custody = {main["asset_id"]: await _checkout(main["asset_id"], "Main asset", doc, current_user, payload.get("asset_condition"))}
        for i in items:
            if i["asset_id"]:
                custody[i["asset_id"]] = await _checkout(i["asset_id"], i["label"], doc, current_user)
        doc = await db.asset_requests.find_one_and_update({"id": rid}, {"$set": {"handover.custody": custody}},
                                                          return_document=ReturnDocument.AFTER, projection={"_id": 0})
        await _hist(doc, "Handover Recorded", current_user, new={"at": at, "asset": main["asset_id"],
                                                                 "items": [i["label"] for i in items]}, remarks=payload.get("remarks"))
        await log_audit(current_user["id"], "asset_request_handover", "asset_request", r["request_id"])
        return _flags(doc)

    @api_router.post("/asset-requests/{rid}/custody-change")
    async def ar_custody_change(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        """After handover: hand over an additional item, or take one item back early (replacement = both)."""
        _require_manager(current_user)
        r = await _get(rid)
        if r["status"] != "Handed Over":
            raise HTTPException(status_code=400, detail="Custody changes apply only to handed-over requests.")
        remarks = _reason(payload.get("remarks"), "Remarks")
        items = list(r["fulfillment"].get("items") or [])
        if payload.get("action") == "add_item":
            new = (await _clean_items([payload.get("item") or {}], r, r["fulfillment"]["main_asset"]["asset_id"]))[0]
            if any(i.get("asset_id") and i["asset_id"] == new["asset_id"] for i in items):
                raise HTTPException(status_code=400, detail="That asset is already part of this request.")
            if new["asset_id"]:
                await _no_conflicts([new["asset_id"]], r["approved_from"], r["approved_to_date"], r["id"])
            new.update({"status": "Handed Over", "handed_over_at": _now(), "added_after_handover": True})
            doc = await _transition(r, {"status": "Handed Over"}, {"$push": {"fulfillment.items": new}})
            if new["asset_id"]:
                await _checkout(new["asset_id"], new["label"], doc, current_user)
            await _hist(doc, "Accessory Added", current_user, new=new, remarks=f"After handover — {remarks}")
        elif payload.get("action") == "return_item":
            item = next((i for i in items if i["id"] == payload.get("item_id") and i.get("status") == "Handed Over"), None)
            if not item:
                raise HTTPException(status_code=400, detail="Item not found or already returned.")
            outcome = payload.get("outcome") or "Returned"
            doc = await _transition(r, {"status": "Handed Over", "fulfillment.items": {"$elemMatch": {"id": item["id"], "status": "Handed Over"}}},
                                    {"$set": {"fulfillment.items.$.status": outcome, "fulfillment.items.$.returned_early": True,
                                              "fulfillment.items.$.returned_at": _now()}})
            if item["asset_id"]:
                await _checkin(item["asset_id"], outcome, payload.get("condition"), doc, current_user)
            await _hist(doc, "Item Returned Early", current_user, old=item, new=outcome, remarks=remarks)
        else:
            raise HTTPException(status_code=400, detail="Unknown custody change.")
        return _flags(await _get(rid))

    async def _ext(r, seq):
        e = next((x for x in r.get("extensions") or [] if x["seq"] == seq), None)
        if not e or e["status"] != "Pending":
            raise HTTPException(status_code=400, detail="No pending extension with this number.")
        if r["status"] not in RESERVING:
            raise HTTPException(status_code=400, detail="The request is no longer active.")
        return e

    @api_router.post("/asset-requests/{rid}/extensions/{seq}/approve")
    async def ar_ext_approve(rid: str, seq: int, payload: dict = Body(default={}), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        e = await _ext(r, seq)
        emp = await db.employees.find_one({"id": r["employee_id"]}, {"_id": 0, "employee_status": 1})
        if (emp or {}).get("employee_status", "Active") != "Active":
            raise HTTPException(status_code=400, detail="The employee is not active — arrange the return instead of extending.")
        for aid in _asset_ids(r):
            _usable(await _asset(aid), r["employee_id"], r["request_id"])
        await _no_conflicts(_asset_ids(r), r["approved_to_date"], e["requested_to_date"], r["id"])
        remarks = (payload or {}).get("remarks")
        doc = await _transition(r, {"status": r["status"], "approved_to_date": e["previous_to_date"],
                                    "extensions": {"$elemMatch": {"seq": seq, "status": "Pending"}}}, {"$set": {
            "approved_to_date": e["requested_to_date"], "extension_status": "Approved",
            "extensions.$.status": "Approved", "extensions.$.reviewed_by": _by(current_user),
            "extensions.$.reviewed_at": _now(), "extensions.$.remarks": remarks,
            "extensions.$.approved_to_date": e["requested_to_date"]},
            "$push": {"approvals": {"seq": len(r.get("approvals") or []) + 1, "type": f"extension {seq}",
                                    "approved_by": _by(current_user), "approved_at": _now(),
                                    "approved_to_date": e["requested_to_date"], "remarks": remarks}}})
        if r["status"] == "Handed Over":
            await db.it_assets.update_many({"temp_custody.request_id": r["request_id"]},
                                           {"$set": {"temp_custody.due_date": e["requested_to_date"]}})
        await _hist(doc, "Extension Approved", current_user, old=e["previous_to_date"], new=e["requested_to_date"], remarks=remarks)
        return _flags(doc)

    @api_router.post("/asset-requests/{rid}/extensions/{seq}/reject")
    async def ar_ext_reject(rid: str, seq: int, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        e = await _ext(r, seq)
        reason = _reason(payload.get("reason"), "Rejection reason")
        doc = await _transition(r, {"extensions": {"$elemMatch": {"seq": seq, "status": "Pending"}}}, {"$set": {
            "extension_status": "Rejected", "extensions.$.status": "Rejected", "extensions.$.reviewed_by": _by(current_user),
            "extensions.$.reviewed_at": _now(), "extensions.$.remarks": reason}})
        await _hist(doc, "Extension Rejected", current_user, old=e["previous_to_date"], new=e["requested_to_date"], remarks=reason)
        return _flags(doc)

    @api_router.post("/asset-requests/{rid}/return")
    async def ar_return(rid: str, payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        r = await _get(rid)
        if r["status"] != "Handed Over":
            raise HTTPException(status_code=400, detail="Only handed-over requests can be returned.")
        at = _stamp(payload.get("return_date"), payload.get("return_time"), "Return")
        if at[:10] < (r["handover"]["at"] or "")[:10]:
            raise HTTPException(status_code=400, detail="Return date cannot be before the handover date.")
        main_outcome = payload.get("main_outcome") or "Returned"
        if main_outcome not in ("Returned", "Damaged"):
            raise HTTPException(status_code=400, detail="The main asset must be physically returned (Returned or Damaged) to close the request.")
        outcomes = {o.get("item_id"): o for o in payload.get("items") or []}
        returned, discrepancies = [], []
        for i in r["fulfillment"].get("items") or []:
            if i.get("status") != "Handed Over":
                returned.append(i)
                continue
            o = outcomes.get(i["id"]) or {}
            st = o.get("outcome") or "Returned"
            if st not in ("Returned", "Missing", "Damaged"):
                raise HTTPException(status_code=400, detail=f"Invalid return outcome for {i['label']}.")
            returned.append({**i, "status": st, "return_note": o.get("note")})
            if st != "Returned":
                discrepancies.append({"item": i["label"], "asset_id": i.get("asset_id"), "outcome": st, "note": o.get("note")})
        if main_outcome == "Damaged":
            discrepancies.insert(0, {"item": "Main asset", "asset_id": r["fulfillment"]["main_asset"]["asset_id"], "outcome": "Damaged"})
        ret = {"at": at, "recorded_at": _now(), "verified_by": _by(current_user), "main_outcome": main_outcome,
               "asset_condition": payload.get("asset_condition"), "accessory_condition": payload.get("accessory_condition"),
               "remarks": payload.get("remarks"), "items": returned, "discrepancies": discrepancies}
        doc = await _transition(r, {"status": "Handed Over", "return": None},
                                {"$set": {"status": "Returned", "return": ret, "fulfillment.items": returned}})
        main_id = r["fulfillment"]["main_asset"]["asset_id"]
        await _checkin(main_id, main_outcome, payload.get("asset_condition"), doc, current_user)
        for i in returned:
            if i.get("asset_id") and not i.get("returned_early"):
                await _checkin(i["asset_id"], i["status"], None, doc, current_user)
            elif not i.get("asset_id") and i.get("status") in ("Missing", "Damaged"):
                a = await _asset(main_id)
                accs = a.get("accessories") or []
                for acc in accs:
                    if acc.get("label", "").strip().lower() == i["label"].strip().lower():
                        acc["note"] = f"{i['status']} at return ({r['request_id']})"
                        if i["status"] == "Missing":
                            acc["given"] = False
                if accs:
                    await db.it_assets.update_one({"asset_id": main_id}, {"$set": {"accessories": accs}})
                await _asset_hist(main_id, f"Accessory {i['status']}", current_user,
                                  f"{i['label']} ×{i['quantity']} {i['status'].lower()} at return on {r['request_id']}", r)
        await _hist(doc, "Asset Returned", current_user, new={"at": at, "main": main_outcome}, remarks=payload.get("remarks"))
        for d in discrepancies:
            await _hist(doc, "Missing Accessory Recorded" if d["outcome"] == "Missing" else "Asset Condition Changed",
                        current_user, new=d)
        await log_audit(current_user["id"], "asset_request_returned", "asset_request", r["request_id"])
        return _flags(doc)

    # ================= REMINDERS (in-app) =================
    async def run_reminders():
        """Idempotent per day: due-tomorrow + daily overdue reminders to the employee; first-overdue alert to managers."""
        from datetime import timedelta
        today = _today()
        tomorrow = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        notify, notify_roles = deps["create_notification"], deps["notify_roles"]
        sent = {"due_soon": 0, "overdue": 0, "admin_overdue": 0}

        async def _emp_users(r):
            return [u["id"] async for u in db.users.find({"employee_id": r["employee_id"], "is_active": {"$ne": False}}, {"id": 1})]

        def _what(r):
            m = (r.get("fulfillment") or {}).get("main_asset") or {}
            return f"{m.get('category') or r['requested']['asset_type']} {m.get('asset_id') or ''}".strip()

        async for r in db.asset_requests.find({"status": "Handed Over", "approved_to_date": tomorrow,
                                                "reminders.due_soon_for": {"$ne": tomorrow}}, {"_id": 0}):
            ok = await db.asset_requests.update_one({"id": r["id"], "reminders.due_soon_for": {"$ne": tomorrow}},
                                                    {"$set": {"reminders.due_soon_for": tomorrow}})
            if ok.modified_count:
                await notify(await _emp_users(r), "Asset due back tomorrow",
                             f"{_what(r)} on {r['request_id']} is due back tomorrow ({tomorrow}). Return it or request an extension.",
                             "warning", "/employee/asset-request")
                sent["due_soon"] += 1
        async for r in db.asset_requests.find({"status": "Handed Over", "approved_to_date": {"$lt": today},
                                                "reminders.overdue_last": {"$ne": today}}, {"_id": 0}):
            ok = await db.asset_requests.update_one({"id": r["id"], "reminders.overdue_last": {"$ne": today}},
                                                    {"$set": {"reminders.overdue_last": today}})
            if not ok.modified_count:
                continue
            ext = " Your extension request is still pending." if r.get("extension_status") == "Pending" else ""
            await notify(await _emp_users(r), "Asset return overdue",
                         f"{_what(r)} on {r['request_id']} was due back on {r['approved_to_date']} and is now overdue.{ext}",
                         "error", "/employee/asset-request")
            sent["overdue"] += 1
            first = await db.asset_requests.update_one(
                {"id": r["id"], "reminders.overdue_admin_for": {"$ne": r["approved_to_date"]}},
                {"$set": {"reminders.overdue_admin_for": r["approved_to_date"]}})
            if first.modified_count:
                await notify_roles(MANAGERS, "Asset request overdue",
                                   f"{r['request_id']}: {r['employee']['full_name']} has not returned {_what(r)} (due {r['approved_to_date']}).",
                                   "warning", "/asset-requests")
                sent["admin_overdue"] += 1
        return sent

    @api_router.post("/asset-requests/reminders/run")
    async def ar_run_reminders(current_user: dict = Depends(get_current_user)):
        _require_manager(current_user)
        return await run_reminders()

    return {"ok": True, "run_reminders": run_reminders}


def start_reminder_scheduler(run_reminders):
    """Daily 09:00 IST in-app due/overdue reminders (APScheduler, same pattern as the Star scheduler)."""
    import logging
    import pytz
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    logger = logging.getLogger("hrms.asset_request.reminders")
    tz = pytz.timezone("Asia/Kolkata")
    scheduler = AsyncIOScheduler(timezone=tz)

    async def _job():
        try:
            logger.info("[asset-request] reminders sent: %s", await run_reminders())
        except Exception:
            logger.exception("[asset-request] reminder job failed")

    scheduler.add_job(_job, CronTrigger(hour=9, minute=0, timezone=tz), id="asset_request_reminders",
                      max_instances=1, coalesce=True, replace_existing=True)
    scheduler.start()
    return scheduler
