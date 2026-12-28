"""Mandatory Policy Acknowledgement — version-specific acks + access restriction.

Enabled only when env POLICY_ACK_ENFORCEMENT_ENABLED == "true". When disabled,
nothing here runs at startup and the gate is a no-op (legacy behaviour).

Collections (additive):
  policy_versions  — immutable published history + at most one draft per policy
  policy_views     — evidence an employee opened a specific version
  policy_ack_records — version-specific acks (legacy policy_acknowledgements is left untouched, read-only)
  settings{_id: policy_compliance_epoch} — bumped on every change that can alter requirements
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from typing import Optional

from fastapi import Body, Depends, HTTPException, Request

ACK_REQUIRED_CODE = "POLICY_ACKNOWLEDGEMENT_REQUIRED"
ACK_REQUIRED_MSG = ("Policy acknowledgement is required. You have pending policies to review "
                    "and acknowledge before accessing this module.")
EPOCH_DOC_ID = "policy_compliance_epoch"
CACHE_TTL_SECONDS = 60

_deps: dict = {}
_clear_cache: dict = {}  # employee_id -> (epoch, department, ts) — only "no pending" results are cached


def content_hash(content) -> str:
    return hashlib.sha256(json.dumps(content or {}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def enabled() -> bool:
    return os.environ.get("POLICY_ACK_ENFORCEMENT_ENABLED", "").strip().lower() == "true"


# Explicit allowlists: (methods, path regex). Everything else is blocked while acks are pending.
_EMPLOYEE_ALLOW = [
    ({"*"}, re.compile(r"^/api/auth/")),
    ({"GET"}, re.compile(r"^/api/policies$")),
    ({"GET"}, re.compile(r"^/api/policies/[^/]+$")),
    ({"GET"}, re.compile(r"^/api/policies/[^/]+/acknowledgement$")),
    ({"POST"}, re.compile(r"^/api/policies/[^/]+/(acknowledge|view)$")),
    ({"GET"}, re.compile(r"^/api/policy-compliance/status$")),
    ({"GET"}, re.compile(r"^/api/employee/dashboard(/weekly-hours)?$")),
    ({"GET"}, re.compile(r"^/api/dashboard/birthdays$")),
    ({"GET"}, re.compile(r"^/api/employee/module-visibility$")),
    ({"GET"}, re.compile(r"^/api/employee-avatars$")),
    ({"GET"}, re.compile(r"^/api/employee/warnings/me$")),
    ({"GET"}, re.compile(r"^/api/employee/profile$")),
    ({"GET"}, re.compile(r"^/api/employee-profile/documents(/[^/]+)*$")),
    ({"GET"}, re.compile(r"^/api/onboarding/my-status$")),
    ({"POST"}, re.compile(r"^/api/onboarding/(upload-document|submit)$")),
    # Additional Employee Information is part of onboarding (added by testing agent)
    ({"GET", "POST"}, re.compile(r"^/api/employee/additional-info$")),
    ({"GET"}, re.compile(r"^/api/documents/secure-url$")),
    ({"GET"}, re.compile(r"^/api/documents/view/__grant$")),
    ({"POST"}, re.compile(r"^/api/documents/compress-upload/(chunk|finish)$")),
    ({"GET"}, re.compile(r"^/api/notifications(/unread-count)?$")),
    ({"PUT", "POST"}, re.compile(r"^/api/notifications/([^/]+/read|mark-all-read)$")),
    ({"DELETE"}, re.compile(r"^/api/notifications/[^/]+$")),  # handlers are scoped to the caller's own rows
]
# Narrow policy-manager exception (existing endpoint RBAC still decides who may write).
_MANAGER_ALLOW = [
    ({"*"}, re.compile(r"^/api/policies(/.*)?$")),
    ({"GET"}, re.compile(r"^/api/admin/policy-acknowledgements(/summary)?$")),
    ({"GET"}, re.compile(r"^/api/admin/policy-acknowledgement/(settings|preview)$")),
    ({"GET"}, re.compile(r"^/api/dashboard(/.*)?$")),
    ({"GET"}, re.compile(r"^/api/(departments|teams)$")),
]


def _match(rules, method: str, path: str) -> bool:
    return any(("*" in m or method in m) and rx.match(path) for m, rx in rules)


def _employee_path_allowed(request: Request) -> bool:
    path, method = request.url.path, request.method.upper()
    if path == "/api/cloudinary/signature" and method == "GET":
        return request.query_params.get("folder") == "documents"
    return _match(_EMPLOYEE_ALLOW, method, path)


async def _is_legacy_baseline(policy: dict) -> bool:
    """True while the policy's current version is the baseline created when versioning was
    switched on (no admin has published a new version since). Acknowledgements recorded before
    versioning existed remain valid for such a baseline — introducing enforcement must never
    turn a completed acknowledgement back into a pending one."""
    src = policy.get("current_version_source")
    if src:
        return src == "legacy_baseline"
    vid = policy.get("current_version_id")
    if not vid:
        return False
    ver = await _deps["db"].policy_versions.find_one({"id": vid}, {"_id": 0, "source": 1})
    return (ver or {}).get("source") == "legacy_baseline"


async def current_ack_lookup(policy: dict, employee_ids: list) -> dict:
    """{employee_id: acknowledged_at} for acks that satisfy the policy's CURRENT published version.
    Version-specific acks live in `policy_ack_records`. A legacy row in `policy_acknowledgements`
    counts when the current version is the legacy baseline (one-time acknowledgement already done),
    or when it carries explicit evidence of the exact content (version label AND content hash equal
    to the current version). A new version published by an admin therefore requires a fresh ack,
    while historical acknowledgements are always preserved and never re-requested."""
    db, pid = _deps["db"], policy["id"]
    ids = [e for e in employee_ids if e]
    if not ids:
        return {}
    out: dict = {}
    if not enabled() or not policy.get("current_version_id") or await _is_legacy_baseline(policy):
        async for a in db.policy_acknowledgements.find({"policy_id": pid, "employee_id": {"$in": ids}},
                                                       {"_id": 0, "employee_id": 1, "acknowledged_at": 1}):
            out[a["employee_id"]] = a.get("acknowledged_at")
        if not enabled() or not policy.get("current_version_id"):
            return out
    chash = policy.get("current_content_hash")
    if chash and policy.get("version"):
        async for a in db.policy_acknowledgements.find(
                {"policy_id": pid, "employee_id": {"$in": ids}, "policy_version": policy["version"],
                 "policy_content_hash": chash},
                {"_id": 0, "employee_id": 1, "acknowledged_at": 1}):
            out[a["employee_id"]] = a.get("acknowledged_at")
    async for a in db.policy_ack_records.find(
            {"policy_id": pid, "policy_version_id": policy["current_version_id"], "employee_id": {"$in": ids}},
            {"_id": 0, "employee_id": 1, "acknowledged_at": 1}):
        out[a["employee_id"]] = a.get("acknowledged_at")
    return out


async def bump_epoch():
    db = _deps["db"]
    await db.settings.update_one({"_id": EPOCH_DOC_ID}, {"$inc": {"epoch": 1}}, upsert=True)
    _clear_cache.clear()


async def _epoch() -> int:
    doc = await _deps["db"].settings.find_one({"_id": EPOCH_DOC_ID}, {"epoch": 1})
    return int((doc or {}).get("epoch", 0))


async def _active_policies() -> list:
    db = _deps["db"]
    return await db.policies.find(
        {"id": {"$nin": list(_deps["HIDDEN_POLICIES"])}, "withdrawn": {"$ne": True},
         "current_version_id": {"$exists": True}},
        {"_id": 0, "content": 0},
    ).to_list(200)


async def pending_for_user(user: dict, use_cache: bool = False) -> list:
    """Authoritative list of current published versions the user still has to acknowledge."""
    if not enabled():
        return []
    emp_id = user.get("employee_id")
    if not emp_id:
        return []
    db = _deps["db"]
    emp = await db.employees.find_one(
        {"id": emp_id}, {"_id": 0, "department": 1, "is_deleted": 1, "employee_status": 1})
    if not emp or emp.get("is_deleted") or emp.get("employee_status") == "Inactive":
        return []
    dept = emp.get("department")
    epoch = await _epoch()
    if use_cache:
        hit = _clear_cache.get(emp_id)
        if hit and hit[0] == epoch and hit[1] == dept and time.time() - hit[2] < CACHE_TTL_SECONDS:
            return []
    from module_visibility import check_module_access
    if not await check_module_access({"role": "employee", "employee_id": emp_id, "id": user.get("id")}, "policies"):
        return []
    # Applicability is evaluated as a plain employee of their CURRENT department, so an
    # admin role never turns every department-specific policy into a requirement.
    pseudo = {"role": "employee", "department": dept, "employee_id": emp_id}
    pending = []
    for p in await _active_policies():
        if not await _deps["is_visible"](p["id"], pseudo, policy=p):
            continue
        if await current_ack_lookup(p, [emp_id]):
            continue
        pending.append({
            "policy_id": p["id"], "name": p.get("name"), "version": p.get("version"),
            "version_id": p.get("current_version_id"), "published_at": p.get("version_published_at"),
            "category": p.get("category"),
        })
    if not pending:
        _clear_cache[emp_id] = (epoch, dept, time.time())
    return pending


async def enforce(request: Request, user: dict):
    """Called from get_current_user on every protected request."""
    if not enabled() or not user.get("employee_id"):
        return
    # Admin / HR Admin access is never restricted by this gate.
    if user.get("role") in _deps["ALL_ADMIN_ROLES"]:
        return
    if _employee_path_allowed(request):
        return
    try:
        pending = await pending_for_user(user, use_cache=True)
    except Exception as exc:
        # A failed lookup must never lock an employee out, and must never be read as
        # "everything is acknowledged" either — allow this request and retry next time.
        _clear_cache.pop(user.get("employee_id"), None)
        try:
            await _deps["log_audit"](user.get("id"), "policy_ack_lookup_failed", "policy_compliance",
                                     None, f"{type(exc).__name__}: {str(exc)[:200]}")
        except Exception:
            pass
        return
    if not pending:
        return
    raise HTTPException(status_code=403, detail={
        "code": ACK_REQUIRED_CODE, "message": ACK_REQUIRED_MSG, "pending_count": len(pending)})


# ---------------------------------------------------------------- startup sync
async def startup_sync():
    """Additive, idempotent: indexes + a baseline published version for each policy."""
    if not enabled():
        return
    db, now = _deps["db"], _deps["get_ist_now"]().isoformat()
    await db.policy_ack_records.create_index(
        [("policy_id", 1), ("employee_id", 1), ("policy_version_id", 1)], unique=True, name="uniq_policy_employee_version")
    await db.policy_ack_records.create_index([("employee_id", 1)])
    await db.policy_versions.create_index([("policy_id", 1), ("status", 1)])
    await db.policy_views.create_index([("employee_id", 1), ("policy_id", 1), ("version_id", 1)], unique=True)
    changed = False
    async for p in db.policies.find({}, {"_id": 0}):
        cur = None
        if p.get("current_version_id"):
            cur = await db.policy_versions.find_one({"id": p["current_version_id"]}, {"_id": 0, "version": 1})
        if cur and cur.get("version") == p.get("version"):
            continue
        baseline = not p.get("current_version_id")
        published_at = (p.get("updated_at") or p.get("created_at") or now) if baseline else now
        vid = str(uuid.uuid4())
        await db.policy_versions.update_many({"policy_id": p["id"], "status": "published"},
                                             {"$set": {"status": "superseded", "superseded_at": now}})
        await db.policy_versions.insert_one({
            "id": vid, "policy_id": p["id"], "version": p.get("version"), "name": p.get("name"),
            "category": p.get("category"), "applicable_to": p.get("applicable_to"),
            "effective_date": p.get("effective_date"), "content": p.get("content"),
            "content_hash": content_hash(p.get("content")), "status": "published", "source": "legacy_baseline" if baseline else "code_deploy",
            "published_at": published_at, "published_by": "system", "created_at": now,
        })
        await db.policies.update_one({"id": p["id"]}, {"$set": {
            "current_version_id": vid, "version_published_at": published_at,
            "current_version_source": "legacy_baseline" if baseline else "code_deploy",
            "current_content_hash": content_hash(p.get("content"))}})
        changed = True
    if changed:
        await bump_epoch()


def _validate_content(content) -> dict:
    """Reject malformed policy content before it can be saved or published."""
    def bad(msg):
        raise HTTPException(status_code=400, detail=f"Invalid policy content: {msg}")
    if not isinstance(content, dict):
        bad("must be an object")
    if not isinstance(content.get("overview", ""), str):
        bad("overview must be text")
    sections = content.get("sections")
    if not isinstance(sections, list) or not sections:
        bad("sections must be a non-empty list")
    for i, sec in enumerate(sections, 1):
        if not isinstance(sec, dict) or not isinstance(sec.get("title"), str) or not sec["title"].strip():
            bad(f"section {i} needs a title")
        for k in ("text", "footer"):
            if k in sec and not isinstance(sec[k], str):
                bad(f"section {i} {k} must be text")
        if "items" in sec and not isinstance(sec["items"], list):
            bad(f"section {i} items must be a list")
        for it in sec.get("items") or []:
            if isinstance(it, dict):
                if not isinstance(it.get("type"), str) or not it["type"].strip():
                    bad(f"section {i}: every leave row needs a type")
            elif not isinstance(it, str):
                bad(f"section {i} items must be text or leave rows")
        t = sec.get("table")
        if t is not None and not (isinstance(t, dict) and isinstance(t.get("headers"), list)
                                  and isinstance(t.get("rows"), list)
                                  and all(isinstance(r, list) for r in t["rows"])):
            bad(f"section {i} table needs headers and rows lists")
    return content


# ---------------------------------------------------------------- routes
def register(api_router, deps: dict):
    _deps.update(deps)
    db = deps["db"]
    get_current_user = deps["get_current_user"]
    log_audit = deps["log_audit"]
    get_ist_now = deps["get_ist_now"]
    WRITERS = deps["ADMIN_ROLES"]
    READERS = deps["ALL_ADMIN_ROLES"]

    def _need(user, roles):
        if user.get("role") not in roles:
            raise HTTPException(status_code=403, detail="Permission denied")

    def _need_enabled():
        if not enabled():
            raise HTTPException(status_code=409, detail="Policy versioning is not enabled on this environment")

    async def _policy(pid):
        p = await db.policies.find_one({"id": pid}, {"_id": 0})
        if not p:
            raise HTTPException(status_code=404, detail="Policy not found")
        return p

    @api_router.get("/policy-compliance/status")
    async def compliance_status(current_user: dict = Depends(get_current_user)):
        if enabled() and current_user.get("role") in READERS:
            # Admin / HR Admin are exempt from the gate — report them as unrestricted.
            return {"enforcement_enabled": True, "exempt": True, "pending_count": 0, "pending": []}
        try:
            pending = await pending_for_user(current_user)
        except Exception:
            # Never report "all acknowledged" on a failed lookup, and never lock the UI.
            return {"enforcement_enabled": enabled(), "lookup_failed": True,
                    "pending_count": 0, "pending": []}
        return {"enforcement_enabled": enabled(), "pending_count": len(pending), "pending": pending}

    @api_router.post("/policies/{policy_id}/view")
    async def record_view(policy_id: str, body: dict = Body(default={}), current_user: dict = Depends(get_current_user)):
        emp_id = current_user.get("employee_id")
        if not emp_id:
            raise HTTPException(status_code=400, detail="Only employees can record policy views")
        p = await _policy(policy_id)
        if not await deps["is_visible"](policy_id, current_user, policy=p):
            raise HTTPException(status_code=403, detail="You do not have access to this policy")
        vid = p.get("current_version_id")
        if body.get("version_id") and body["version_id"] != vid:
            raise HTTPException(status_code=409, detail={"code": "POLICY_VERSION_STALE",
                                                         "message": "This policy was updated. Please review the latest version."})
        await db.policy_views.update_one(
            {"employee_id": emp_id, "policy_id": policy_id, "version_id": vid},
            {"$setOnInsert": {"id": str(uuid.uuid4()), "viewed_at": get_ist_now().isoformat(),
                              "user_id": current_user.get("id")}},
            upsert=True)
        return {"ok": True, "version_id": vid}

    @api_router.get("/policies/{policy_id}/versions")
    async def list_versions(policy_id: str, current_user: dict = Depends(get_current_user)):
        _need(current_user, READERS)
        p = await _policy(policy_id)
        rows = await db.policy_versions.find({"policy_id": policy_id}, {"_id": 0}).sort("created_at", -1).to_list(200)
        for r in rows:
            r["ack_count"] = await db.policy_ack_records.count_documents(
                {"policy_id": policy_id, "policy_version_id": r["id"]})
        legacy = await db.policy_acknowledgements.count_documents({"policy_id": policy_id})
        return {"policy_id": policy_id, "current_version_id": p.get("current_version_id"),
                "withdrawn": bool(p.get("withdrawn")), "legacy_ack_count": legacy,
                "enforcement_enabled": enabled(), "versions": rows}

    @api_router.put("/policies/{policy_id}/draft")
    async def save_draft(policy_id: str, body: dict = Body(...), current_user: dict = Depends(get_current_user)):
        _need(current_user, WRITERS)
        _need_enabled()
        p = await _policy(policy_id)
        version = str(body.get("version") or "").strip()
        content = body.get("content")
        if not version:
            raise HTTPException(status_code=400, detail="Version label is required")
        content = _validate_content({**(p.get("content") or {}), **(content if isinstance(content, dict) else {"sections": None})})
        if await db.policy_versions.find_one({"policy_id": policy_id, "version": version,
                                              "status": {"$in": ["published", "superseded"]}}, {"_id": 1}) \
                or version == p.get("version"):
            raise HTTPException(status_code=400, detail="This version label was already published; choose a new one")
        now = get_ist_now().isoformat()
        fields = {"version": version, "content": content, "change_summary": (body.get("change_summary") or "").strip(),
                  "effective_date": body.get("effective_date") or p.get("effective_date"),
                  "name": p.get("name"), "category": p.get("category"), "applicable_to": p.get("applicable_to"),
                  "updated_at": now, "updated_by": current_user.get("id")}
        await db.policy_versions.update_one(
            {"policy_id": policy_id, "status": "draft"},
            {"$set": fields, "$setOnInsert": {"id": str(uuid.uuid4()), "policy_id": policy_id, "status": "draft",
                                              "source": "admin_publish", "created_at": now,
                                              "created_by": current_user.get("id")}},
            upsert=True)
        await log_audit(current_user["id"], "save_policy_draft", "policy", policy_id, f"Draft v{version} saved")
        return await db.policy_versions.find_one({"policy_id": policy_id, "status": "draft"}, {"_id": 0})

    @api_router.delete("/policies/{policy_id}/draft")
    async def discard_draft(policy_id: str, current_user: dict = Depends(get_current_user)):
        _need(current_user, WRITERS)
        res = await db.policy_versions.update_one(
            {"policy_id": policy_id, "status": "draft"},
            {"$set": {"status": "discarded", "discarded_at": get_ist_now().isoformat(),
                      "discarded_by": current_user.get("id")}})
        if res.modified_count:
            await log_audit(current_user["id"], "discard_policy_draft", "policy", policy_id)
        return {"ok": True, "discarded": res.modified_count}

    @api_router.post("/policies/{policy_id}/publish")
    async def publish(policy_id: str, body: dict = Body(default={}), current_user: dict = Depends(get_current_user)):
        _need(current_user, WRITERS)
        _need_enabled()
        p = await _policy(policy_id)
        draft = await db.policy_versions.find_one({"policy_id": policy_id, "status": "draft"}, {"_id": 0})
        if not draft:
            raise HTTPException(status_code=400, detail="No draft to publish")
        _validate_content(draft.get("content"))
        expected = body.get("expected_current_version_id")
        if expected is not None and expected != p.get("current_version_id"):
            raise HTTPException(status_code=409, detail="Another version was published meanwhile. Reload and review.")
        now = get_ist_now().isoformat()
        # Compare-and-set on the current version guards against concurrent publication.
        res = await db.policies.update_one(
            {"id": policy_id, "current_version_id": p.get("current_version_id")},
            {"$set": {"content": draft["content"], "version": draft["version"],
                      "effective_date": draft.get("effective_date"), "current_version_id": draft["id"],
                      "version_published_at": now, "current_content_hash": content_hash(draft["content"]),
                      "current_version_source": "admin_publish",
                      "managed_in_app": True,
                      "updated_at": now}})
        if not res.modified_count:
            raise HTTPException(status_code=409, detail="Another version was published meanwhile. Reload and review.")
        if p.get("current_version_id"):
            await db.policy_versions.update_one({"id": p["current_version_id"]},
                                                {"$set": {"status": "superseded", "superseded_at": now}})
        await db.policy_versions.update_one({"id": draft["id"]}, {"$set": {
            "status": "published", "published_at": now, "published_by": current_user.get("id"),
            "published_by_name": current_user.get("name") or current_user.get("username")}})
        await bump_epoch()
        await log_audit(current_user["id"], "publish_policy_version", "policy", policy_id,
                        f"Published v{draft['version']} (was v{p.get('version')})")
        return {"ok": True, "current_version_id": draft["id"], "version": draft["version"]}

    @api_router.post("/policies/{policy_id}/withdraw")
    async def withdraw(policy_id: str, body: dict = Body(default={}), current_user: dict = Depends(get_current_user)):
        _need(current_user, WRITERS)
        _need_enabled()
        await _policy(policy_id)
        restore = bool(body.get("restore"))
        reason = (body.get("reason") or "").strip()
        if not restore and not reason:
            raise HTTPException(status_code=400, detail="A reason is required to withdraw a policy")
        await db.policies.update_one({"id": policy_id}, {"$set": {
            "withdrawn": not restore, "withdrawn_reason": None if restore else reason,
            "updated_at": get_ist_now().isoformat()}})
        await bump_epoch()
        await log_audit(current_user["id"], "restore_policy" if restore else "withdraw_policy", "policy",
                        policy_id, reason or None)
        return {"ok": True, "withdrawn": not restore}


async def acknowledge(policy: dict, body: dict, request: Request, current_user: dict) -> dict:
    """Version-specific, idempotent acknowledgement by the logged-in employee only."""
    db, now = _deps["db"], _deps["get_ist_now"]().isoformat()
    emp_id = current_user["employee_id"]
    pid, vid = policy["id"], policy.get("current_version_id")
    if policy.get("withdrawn") or not vid:
        raise HTTPException(status_code=409, detail="This policy is not currently published")
    if body.get("version_id") and body["version_id"] != vid:
        raise HTTPException(status_code=409, detail={"code": "POLICY_VERSION_STALE",
                                                     "message": "This policy was updated. Please review the latest version."})
    if (await current_ack_lookup(policy, [emp_id])).get(emp_id):
        existing = (await current_ack_lookup(policy, [emp_id]))[emp_id]
        return {"ok": True, "already_acknowledged": True, "acknowledged_at": existing,
                "pending_count": len(await pending_for_user(current_user))}
    if not await db.policy_views.find_one({"employee_id": emp_id, "policy_id": pid, "version_id": vid}, {"_id": 1}):
        raise HTTPException(status_code=400, detail={"code": "POLICY_NOT_VIEWED",
                                                     "message": "Please open and read the policy before acknowledging."})
    emp = await db.employees.find_one({"id": emp_id}, {"_id": 0, "full_name": 1, "department": 1, "team": 1,
                                                       "designation": 1, "custom_employee_id": 1}) or {}
    doc = {
        "id": str(uuid.uuid4()), "policy_id": pid, "policy_name": policy.get("name"),
        "policy_version_id": vid, "policy_version": policy.get("version"),
        "policy_content_hash": policy.get("current_content_hash"),
        "employee_id": emp_id, "employee_name": emp.get("full_name") or current_user.get("name") or "",
        "employee_code": emp.get("custom_employee_id"), "department": emp.get("department"),
        "team": emp.get("team"), "designation": emp.get("designation"),
        "role": current_user.get("role"), "user_id": current_user.get("id"),
        "acknowledged_at": now, "ack_source": "employee_portal",
        "statement": "I confirm that I have read and acknowledged this policy.",
        "ip": request.client.host if request.client else None,
        "user_agent": (request.headers.get("user-agent") or "")[:300],
    }
    try:
        await db.policy_ack_records.insert_one(doc)
    except Exception:  # unique index race → already acknowledged
        pass
    else:
        await _deps["log_audit"](current_user.get("id"), "acknowledge_policy", "policy", pid,
                                 f"{doc['employee_name']} acknowledged {policy.get('name')} v{policy.get('version')}")
    ack_at = (await current_ack_lookup(policy, [emp_id])).get(emp_id) or now
    return {"ok": True, "already_acknowledged": False, "acknowledged_at": ack_at,
            "pending_count": len(await pending_for_user(current_user))}
