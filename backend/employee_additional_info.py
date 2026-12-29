"""Additional Employee Information + dynamic form builder.

- Field definitions live in `employee_info_fields` (immutable ids, archive/restore,
  schema versions, audit). The eleven approved fields are seeded once, idempotently.
- Submissions live in `employee_info_submissions` (draft / submitted / returned /
  verified, values keyed by FIELD ID so labels and types can change freely).
- Aadhaar/PAN values are encrypted at rest with EMPLOYEE_PII_KEY (AES-GCM) and masked
  by default; a full reveal or a sensitive export is an explicit, audited action.
"""
import base64
import hashlib
import io
import os
import re
import uuid
from datetime import datetime
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Body, Depends, HTTPException, Query

D: dict = {}
FIELDS = "employee_info_fields"
SUBS = "employee_info_submissions"
AUDIT = "employee_info_access_audit"

DRAFT, SUBMITTED, RETURNED, VERIFIED, NOT_SUBMITTED = (
    "draft", "submitted", "returned", "verified", "not_submitted")
STATUS_LABEL = {DRAFT: "Draft", SUBMITTED: "Submitted / Pending Verification",
                RETURNED: "Returned for Correction", VERIFIED: "Verified",
                NOT_SUBMITTED: "Not Submitted"}
TYPES = ("text", "textarea", "number", "email", "phone", "date", "dropdown", "checkbox")
BLOOD = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown"]

SEED = [
    ("full_name_aadhaar", "Full Name as per Aadhaar", "text", True, None, None),
    ("personal_email", "Personal Email ID", "email", True, None, None),
    ("fathers_name", "Father's Name", "text", True, None, None),
    ("permanent_address", "Permanent Address", "textarea", True, None, None),
    ("date_of_birth", "Date of Birth", "date", True, None, None),
    ("contact_number", "Contact Number", "phone", True, None, None),
    ("emergency_contact_1", "Emergency Contact Number 1", "phone", True, None, None),
    ("emergency_contact_2", "Emergency Contact Number 2", "phone", False, None, None),
    ("aadhaar_number", "Aadhaar Number", "text", True, "aadhaar", "sensitive"),
    ("pan_number", "PAN Number", "text", True, "pan", "sensitive"),
    ("blood_group", "Blood Group", "dropdown", False, None, None),
]


def _db():
    return D["db"]


def _now():
    return D["get_ist_now"]()


# ---------------------------------------------------------------- encryption
def _key() -> bytes:
    raw = os.environ["EMPLOYEE_PII_KEY"].encode()
    return hashlib.sha256(raw).digest()


def encrypt(value: str) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(_key()).encrypt(nonce, str(value).encode(), None)
    return "enc:v1:" + base64.b64encode(nonce + ct).decode()


def decrypt(value: str) -> str:
    if not isinstance(value, str) or not value.startswith("enc:v1:"):
        return value  # legacy plain value — returned as stored, never destroyed
    blob = base64.b64decode(value[7:])
    return AESGCM(_key()).decrypt(blob[:12], blob[12:], None).decode()


def mask(kind: str, plain: str) -> str:
    plain = str(plain or "")
    if not plain:
        return ""
    if kind == "aadhaar":
        return "XXXX XXXX " + plain[-4:]
    return (plain[:2] + "X" * max(0, len(plain) - 5) + plain[-3:]) if len(plain) > 5 else "XXXXX"


# ---------------------------------------------------------------- options
def norm_options(raw) -> list:
    """Accepts the legacy ["A+", "B+"] shape and the current
    [{"id","label","order","archived"}] shape and always returns the latter.
    A legacy option keeps its label as its id, so employee values stored against the
    old labels stay associated even after the label is renamed."""
    out = []
    for i, opt in enumerate(raw or [], start=1):
        if isinstance(opt, dict):
            oid = str(opt.get("id") or opt.get("label") or "").strip()
            if not oid:
                continue
            out.append({"id": oid, "label": (opt.get("label") or oid).strip(),
                        "order": int(opt.get("order") or i),
                        "archived": bool(opt.get("archived"))})
        else:
            label = str(opt).strip()
            if label:
                out.append({"id": label, "label": label, "order": i, "archived": False})
    return sorted(out, key=lambda o: o["order"])


def field_options(field: dict) -> list:
    return norm_options(field.get("options"))


def active_options(field: dict) -> list:
    return [o for o in field_options(field) if not o.get("archived")]


def is_option_field(field: dict) -> bool:
    """A dropdown is always option based; a checkbox is a group only when options exist,
    so an existing standalone boolean checkbox keeps working unchanged."""
    t = field.get("type")
    return t == "dropdown" or (t == "checkbox" and bool(active_options(field)))


def clean_options(raw, label: str) -> list:
    """Validates an administrator's option list: trims, rejects blank, whitespace-only
    and duplicate values, and keeps the stable id of every existing option."""
    cleaned, seen = [], set()
    for i, raw_opt in enumerate(raw or [], start=1):
        opt = raw_opt if isinstance(raw_opt, dict) else {"label": str(raw_opt)}
        text = re.sub(r"\s+", " ", str(opt.get("label") or "")).strip()
        if not text:
            raise HTTPException(status_code=400, detail=(
                f"{label}: an option cannot be blank. Remove it or give it a value."))
        key = text.casefold()
        if key in seen and not opt.get("archived"):
            raise HTTPException(status_code=400, detail=(
                f"{label}: '{text}' is listed more than once. Each option must be unique."))
        seen.add(key)
        cleaned.append({"id": str(opt.get("id") or text), "label": text, "order": i,
                        "archived": bool(opt.get("archived"))})
    return cleaned


def display_value(field: dict, value):
    """The human text for a stored value: option labels for option based fields, the raw
    value for anything else, and the value itself for a legacy entry that no longer
    matches a configured option."""
    if value in (None, ""):
        return ""
    labels = {o["id"]: o["label"] for o in field_options(field)}
    if isinstance(value, list):
        return ", ".join(str(labels.get(v, v)) for v in value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(labels.get(value, value))


# ---------------------------------------------------------------- validation
def is_blank(value) -> bool:
    if isinstance(value, list):
        return len([v for v in value if str(v).strip()]) == 0
    if isinstance(value, bool):
        return False
    return value is None or str(value).strip() == ""


def _check_options(field: dict, value, label: str) -> Optional[str]:
    allowed = {o["id"] for o in active_options(field)}
    chosen = value if isinstance(value, list) else [value]
    unknown = [c for c in chosen if c not in allowed]
    if unknown:
        return (f"{label}: '{unknown[0]}' is not one of the current options. "
                "Choose one of the configured options.")
    return None


def validate(field: dict, value) -> Optional[str]:
    label, ftype = field["label"], field["type"]
    # A checkbox GROUP (a checkbox field with configured options) carries a list of
    # option ids; a standalone boolean checkbox keeps its existing semantics.
    if isinstance(value, list):
        if field.get("required") and is_blank(value):
            return f"{label}: select at least one option."
        return None if is_blank(value) else _check_options(field, value, label)
    empty = value is None or (isinstance(value, str) and not value.strip())
    if field.get("required") and ftype != "checkbox" and empty:
        return f"{label} is required."
    if empty:
        return None
    v = str(value).strip()
    rule = field.get("validation")
    if rule == "aadhaar" and not re.fullmatch(r"\d{12}", v.replace(" ", "")):
        return f"{label} must be a 12-digit number."
    if rule == "pan" and not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", v.upper()):
        return f"{label} must be a valid 10-character PAN."
    if ftype == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", v):
        return f"{label} must be a valid email address."
    if ftype == "phone" and not re.fullmatch(r"[0-9+\-\s]{7,15}", v):
        return f"{label} must be a valid phone number."
    if ftype == "number" and not re.fullmatch(r"-?\d+(\.\d+)?", v):
        return f"{label} must be a number."
    if ftype == "date":
        try:
            if datetime.strptime(v[:10], "%Y-%m-%d").date() > _now().date():
                return f"{label} cannot be a future date."
        except ValueError:
            return f"{label} must be a valid date."
    if is_option_field(field):
        return _check_options(field, v, label)
    return None


def normalise(field: dict, value):
    if isinstance(value, list):
        return [v.strip() if isinstance(v, str) else v for v in value if str(v).strip()]
    if field.get("validation") == "pan" and isinstance(value, str):
        return value.strip().upper()
    if field.get("validation") == "aadhaar" and isinstance(value, str):
        return value.replace(" ", "").strip()
    return value.strip() if isinstance(value, str) else value


# ---------------------------------------------------------------- definitions
async def seed_fields():
    """Idempotent: a restart never recreates an archived field, nor resets a label,
    type, required flag, order or option list that an administrator changed."""
    for order, (fid, label, ftype, required, rule, access) in enumerate(SEED, start=1):
        if await _db()[FIELDS].find_one({"id": fid}, {"_id": 1}):
            continue
        await _db()[FIELDS].insert_one({
            "id": fid, "label": label, "type": ftype, "required": required,
            "order": order, "options": BLOOD if fid == "blood_group" else None,
            "validation": rule, "access": access, "active": True, "archived": False,
            "seeded": True, "config_version": 1, "created_at": _now().isoformat(),
            "history": [{"action": "seeded", "at": _now().isoformat()}]})
    await _db()[FIELDS].create_index("id", unique=True)
    await _db()[SUBS].create_index("employee_id", unique=True)


def shape(field: dict) -> dict:
    """The field as the UI and the validators see it: options always in the
    {id,label,order,archived} shape, plus the derived option helpers."""
    opts = field_options(field)
    return {**field, "options": opts,
            "active_options": [o for o in opts if not o.get("archived")],
            "option_based": is_option_field({**field, "options": opts})}


async def active_fields() -> list:
    rows = await _db()[FIELDS].find({"archived": {"$ne": True}, "active": True},
                                    {"_id": 0}).sort("order", 1).to_list(200)
    return [shape(f) for f in rows]


async def all_fields() -> list:
    rows = await _db()[FIELDS].find({}, {"_id": 0}).sort("order", 1).to_list(200)
    return [shape(f) for f in rows]


async def schema_version() -> str:
    rows = await all_fields()
    raw = "|".join(f"{f['id']}:{f.get('config_version', 1)}" for f in rows)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- submissions
def _is_sensitive(field: dict) -> bool:
    return field.get("access") == "sensitive"


async def read_values(sub: dict, fields: list, reveal: bool = False) -> dict:
    out = {}
    for f in fields:
        raw = (sub.get("values") or {}).get(f["id"])
        if raw is None:
            continue
        if _is_sensitive(f):
            plain = decrypt(raw)
            out[f["id"]] = plain if reveal else mask(f.get("validation") or "pan", plain)
        else:
            out[f["id"]] = raw
    return out


async def get_submission(employee_id: str, reveal: bool = False) -> dict:
    fields = await all_fields()
    sub = await _db()[SUBS].find_one({"employee_id": employee_id}, {"_id": 0})
    active = [f for f in fields if not f.get("archived") and f.get("active")]
    if not sub:
        return {"employee_id": employee_id, "status": NOT_SUBMITTED,
                "status_label": STATUS_LABEL[NOT_SUBMITTED], "values": {},
                "display_values": {}, "legacy_values": [], "fields": active,
                "archived_fields": [], "history": [], "schema_version": await schema_version()}
    values = await read_values(sub, fields, reveal)
    legacy = [f for f in fields if (f.get("archived") or not f.get("active"))
              and f["id"] in (sub.get("values") or {})]
    by_id = {f["id"]: f for f in fields}
    display = {fid: display_value(by_id[fid], v) for fid, v in values.items() if fid in by_id}
    # A value stored against an option that was since removed, or captured before the
    # field became option based, is kept and flagged rather than rewritten.
    legacy_values = [fid for fid, v in values.items()
                     if fid in by_id and is_option_field(by_id[fid]) and not is_blank(v)
                     and [c for c in (v if isinstance(v, list) else [v])
                          if c not in {o["id"] for o in active_options(by_id[fid])}]]
    return {**{k: v for k, v in sub.items() if k != "values"},
            "status_label": STATUS_LABEL.get(sub.get("status"), sub.get("status")),
            "values": values, "display_values": display, "legacy_values": legacy_values,
            "fields": active, "archived_fields": legacy, "sensitive_masked": not reveal}


async def save_submission(employee_id: str, emp: dict, payload: dict, submit: bool,
                           actor: dict) -> dict:
    sub = await _db()[SUBS].find_one({"employee_id": employee_id}, {"_id": 0})
    if sub and sub.get("status") in (SUBMITTED, VERIFIED) and actor.get("role") == "employee":
        raise HTTPException(status_code=400, detail=(
            "This submission is with HR and cannot be edited. HR can return it for correction."))
    fields = await active_fields()
    by_id = {f["id"]: f for f in fields}
    errors = []
    values = dict((sub or {}).get("values") or {})
    for fid, raw in (payload or {}).items():
        f = by_id.get(fid)
        if not f:
            continue  # unknown or archived field: ignored, existing value untouched
        # A sensitive field that still carries the masked value was never edited:
        # keep the stored encrypted number instead of failing validation on "XXXX...".
        if _is_sensitive(f) and values.get(fid) and isinstance(raw, str):
            stored_plain = decrypt(values[fid])
            if raw.strip() == mask(f.get("validation") or "pan", stored_plain):
                continue
        value = normalise(f, raw)
        if submit or (value not in (None, "")):
            err = validate(f, value)
            if err:
                errors.append(err)
                continue
        values[fid] = encrypt(str(value)) if (_is_sensitive(f) and value not in (None, "")) else value
    if submit:
        for f in fields:
            if not f.get("required"):
                continue
            if f.get("type") == "checkbox" and not is_option_field(f):
                continue  # a standalone boolean checkbox keeps its own semantics
            if is_blank(values.get(f["id"])):
                errors.append(f"{f['label']}: select at least one option."
                              if is_option_field(f) else f"{f['label']} is required.")
    if errors:
        unique = sorted(set(errors))
        detail = "; ".join(unique[:6])
        if len(unique) > 6:
            detail += f"; and {len(unique) - 6} more."
        raise HTTPException(status_code=400, detail=detail)
    status = SUBMITTED if submit else DRAFT
    by_hr = (actor.get("role") or "") != "employee"
    action = "submitted" if submit else ("edited_by_hr" if by_hr else "draft_saved")
    entry = {"action": action, "by": actor.get("id"),
             "by_name": actor.get("full_name") or actor.get("name") or actor.get("username"), "at": _now().isoformat()}
    doc = {"employee_id": employee_id, "emp_name": emp.get("full_name"),
           "emp_code": D["emp_display_id"](emp), "department": emp.get("department"),
           "team": emp.get("team"), "status": status, "values": values,
           "schema_version": await schema_version(), "updated_at": _now().isoformat(),
           "submitted_at": _now().isoformat() if submit else (sub or {}).get("submitted_at")}
    await _db()[SUBS].update_one({"employee_id": employee_id},
                                 {"$set": doc, "$push": {"history": entry},
                                  "$setOnInsert": {"id": str(uuid.uuid4()),
                                                   "created_at": _now().isoformat()}},
                                 upsert=True)
    return await get_submission(employee_id)


PROFILE_MAP = {"personal_email": "personal_email", "date_of_birth": "date_of_birth",
               "contact_number": "personal_phone", "permanent_address": "permanent_address",
               "fathers_name": "fathers_name", "blood_group": "blood_group",
               "emergency_contact_1": "emergency_contact", "emergency_contact_2": "emergency_contact_2",
               "full_name_aadhaar": "name_as_per_aadhaar"}


async def return_submission(employee_id: str, reason: str, actor: dict) -> dict:
    reason = (reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="A correction remark is required.")
    res = await _db()[SUBS].update_one(
        {"employee_id": employee_id, "status": {"$in": [SUBMITTED, VERIFIED]}},
        {"$set": {"status": RETURNED, "returned_reason": reason,
                  "returned_by_name": actor.get("full_name") or actor.get("name") or actor.get("username"),
                  "returned_at": _now().isoformat()},
         "$push": {"history": {"action": "returned", "reason": reason,
                               "by_name": actor.get("full_name") or actor.get("name") or actor.get("username"),
                               "at": _now().isoformat()}}})
    if not res.matched_count:
        raise HTTPException(status_code=400, detail="There is nothing to return.")
    await D["notify_employee"](employee_id, "Additional information returned for correction", reason)
    return await get_submission(employee_id)


async def sync_profile(employee_id: str, values: dict) -> int:
    """Pushes the verified values into the employee profile. Returns matched count."""
    update = {PROFILE_MAP[k]: v for k, v in values.items() if k in PROFILE_MAP}
    update["additional_info_verified_at"] = _now().isoformat()
    emp_doc = await _db().employees.find_one({"id": employee_id}, {"_id": 0, "phone_number": 1})
    if values.get("contact_number") and not (emp_doc or {}).get("phone_number"):
        update["phone_number"] = values["contact_number"]
    res = await _db().employees.update_one({"id": employee_id}, {"$set": update})
    return res.matched_count


async def verify_submission(employee_id: str, actor: dict) -> dict:
    sub = await _db()[SUBS].find_one({"employee_id": employee_id}, {"_id": 0})
    if not sub or sub.get("status") not in (SUBMITTED, RETURNED):
        raise HTTPException(status_code=400, detail="There is no submitted information to verify.")
    fields = await active_fields()
    values = await read_values(sub, fields, reveal=True)
    for f in fields:
        err = validate(f, values.get(f["id"]))
        if err:
            raise HTTPException(status_code=400, detail=f"Cannot verify: {err}")
    # Profile synchronisation FIRST — the submission is only marked Verified if it worked.
    # The official phone number stays HR-owned; it is only filled from the employee's
    # contact number when the profile has none, so an existing number is never replaced.
    matched = await sync_profile(employee_id, values)
    if matched != 1:
        raise HTTPException(status_code=500, detail=(
            "The employee profile could not be updated, so the information has NOT been marked "
            "verified. Nothing was changed."))
    await _db()[SUBS].update_one({"employee_id": employee_id}, {
        "$set": {"status": VERIFIED, "verified_by": actor.get("id"),
                 "verified_by_name": actor.get("full_name") or actor.get("name") or actor.get("username"),
                 "verified_at": _now().isoformat(), "returned_reason": None},
        "$push": {"history": {"action": "verified", "by": actor.get("id"),
                              "by_name": actor.get("full_name") or actor.get("name") or actor.get("username"),
                              "at": _now().isoformat()}}})
    return await get_submission(employee_id)


# ---------------------------------------------------------------- excel
def _safe(v) -> str:
    s = "" if v is None else str(v)
    return ("'" + s) if s[:1] in ("=", "+", "-", "@") else s


async def export_excel(rows: list, fields: list, include_sensitive: bool) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Additional Information"
    headers = ["Employee ID", "Employee Name", "Department", "Team", "Status"] + \
              [f["label"] for f in fields]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        line = [_safe(r.get("emp_code")), _safe(r.get("emp_name")), _safe(r.get("department")),
                _safe(r.get("team")), STATUS_LABEL.get(r.get("status"), r.get("status"))]
        for f in fields:
            raw = (r.get("values") or {}).get(f["id"], "")
            # Sensitive values arrive already masked or revealed; everything else is
            # rendered through the option labels so no internal id reaches the sheet.
            line.append(_safe(raw if _is_sensitive(f) else display_value(f, raw)))
        ws.append(line)
    for col in ws.iter_cols(min_row=2):
        for cell in col:
            cell.number_format = "@"  # identifiers, phone, Aadhaar and PAN stay text
    for i, h in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(14, min(38, len(h) + 6))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def audit(actor: dict, action: str, employee_ids: list, note: str = ""):
    await _db()[AUDIT].insert_one({
        "id": str(uuid.uuid4()), "action": action, "actor_id": actor.get("id"),
        "actor_name": actor.get("full_name") or actor.get("name") or actor.get("username"),
        "actor_role": actor.get("role"), "employee_ids": employee_ids[:500],
        "employee_count": len(employee_ids), "note": note, "at": _now().isoformat()})


# ---------------------------------------------------------------- router
def get_router(deps: dict) -> APIRouter:
    D.update(deps)
    router = APIRouter(prefix="/api", tags=["additional-info"])
    get_current_user = D["get_current_user"]
    require_any_admin = D["require_any_admin"]

    def _reveal_allowed(user: dict) -> bool:
        return (user or {}).get("role") in ("admin", "hr", "super_admin", "hr_admin")

    async def _emp(user: dict) -> dict:
        emp = await _db().employees.find_one({"id": user.get("employee_id"),
                                              "is_deleted": {"$ne": True}}, {"_id": 0})
        if not emp:
            raise HTTPException(status_code=404, detail="No employee profile linked")
        return emp

    # ---- employee side (own record only; identity comes from the session)
    @router.get("/employee/additional-info")
    async def my_info(current_user: dict = Depends(get_current_user)):
        emp = await _emp(current_user)
        docs = await _db().onboarding_documents.find(
            {"employee_id": emp["id"]}, {"_id": 0, "document_type": 1, "status": 1}).to_list(50)
        uploaded = {d["document_type"] for d in docs
                    if (d.get("status") or "not_uploaded") != "not_uploaded"}
        required = [d for d in D["required_documents"] if d.get("required")]
        data = await get_submission(emp["id"])
        pending = [d for d in required if d["type"] not in uploaded]
        data["documents_submitted"] = not pending
        data["pending_documents"] = [d["label"] for d in pending]
        return data

    @router.post("/employee/additional-info")
    async def save_my_info(body: dict = Body(...), current_user: dict = Depends(get_current_user)):
        emp = await _emp(current_user)
        return await save_submission(emp["id"], emp, body.get("values") or {},
                                      bool(body.get("submit")),
                                      {**current_user, "role": "employee"})

    # ---- HR / admin review
    @router.get("/admin/additional-info")
    async def list_info(search: Optional[str] = None, status: Optional[str] = None,
                        current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        fields = await all_fields()
        subs = await _db()[SUBS].find({}, {"_id": 0}).to_list(5000)
        out = []
        for s in subs:
            s["values"] = await read_values(s, fields, reveal=False)
            s["status_label"] = STATUS_LABEL.get(s.get("status"), s.get("status"))
            out.append(s)
        if status and status != "all":
            out = [r for r in out if r.get("status") == status]
        q = (search or "").strip().lower()
        if q:
            out = [r for r in out if q in str(r.get("emp_name", "")).lower()
                   or q in str(r.get("emp_code", "")).lower()
                   or q in str(r.get("department", "")).lower()]
        out.sort(key=lambda r: str(r.get("emp_name") or "").lower())
        return {"rows": out, "fields": [f for f in fields if not f.get("archived")],
                "statuses": STATUS_LABEL}

    @router.get("/admin/additional-info/{employee_id}")
    async def one_info(employee_id: str, reveal: bool = False,
                       current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        if reveal and not _reveal_allowed(current_user):
            raise HTTPException(status_code=403, detail="Not permitted to reveal full values")
        if reveal:
            await audit(current_user, "reveal_sensitive", [employee_id],
                        "Full Aadhaar/PAN revealed for HR verification")
        return await get_submission(employee_id, reveal=reveal)

    @router.put("/admin/additional-info/{employee_id}")
    async def hr_edit(employee_id: str, body: dict = Body(...),
                      current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        emp = await _db().employees.find_one({"id": employee_id}, {"_id": 0})
        if not emp:
            raise HTTPException(status_code=404, detail="Employee not found")
        before = await _db()[SUBS].find_one({"employee_id": employee_id}, {"_id": 0, "status": 1})
        await save_submission(employee_id, emp, body.get("values") or {}, False, current_user)
        # An HR correction never changes the stage of the record: a verified record stays
        # verified, a pending one stays pending, a returned one stays returned.
        keep = (before or {}).get("status") or SUBMITTED
        await _db()[SUBS].update_one({"employee_id": employee_id}, {"$set": {"status": keep}})
        # A correction on an already verified record is pushed to the profile straight
        # away, so the profile and the verified submission can never drift apart.
        if keep == VERIFIED:
            fresh = await _db()[SUBS].find_one({"employee_id": employee_id}, {"_id": 0})
            await sync_profile(employee_id,
                               await read_values(fresh, await active_fields(), reveal=True))
        return await get_submission(employee_id)

    @router.post("/admin/additional-info/{employee_id}/return")
    async def hr_return(employee_id: str, body: dict = Body(...),
                        current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        return await return_submission(employee_id, body.get("reason") or "", current_user)

    @router.post("/admin/additional-info/{employee_id}/verify")
    async def hr_verify(employee_id: str, current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        out = await verify_submission(employee_id, current_user)
        await D["notify_employee"](employee_id, "Additional information verified",
                                    "Your submitted information has been verified by HR.")
        return out

    @router.post("/admin/additional-info/{employee_id}/request")
    async def hr_request(employee_id: str, current_user: dict = Depends(get_current_user)):
        """Ask an EXISTING employee for the information without reopening onboarding."""
        require_any_admin(current_user)
        emp = await _db().employees.find_one({"id": employee_id}, {"_id": 0})
        if not emp:
            raise HTTPException(status_code=404, detail="Employee not found")
        existing = await _db()[SUBS].find_one({"employee_id": employee_id}, {"_id": 0, "status": 1})
        if (existing or {}).get("status") == VERIFIED:
            raise HTTPException(status_code=400, detail="This employee is already verified.")
        await _db()[SUBS].update_one({"employee_id": employee_id}, {
            "$set": {"emp_name": emp.get("full_name"), "emp_code": D["emp_display_id"](emp),
                     "department": emp.get("department"), "team": emp.get("team"),
                     "requested_by_name": current_user.get("full_name"),
                     "requested_at": _now().isoformat()},
            "$setOnInsert": {"id": str(uuid.uuid4()), "status": NOT_SUBMITTED, "values": {},
                             "created_at": _now().isoformat()},
            "$push": {"history": {"action": "requested_by_hr",
                                  "by_name": current_user.get("full_name"),
                                  "at": _now().isoformat()}}}, upsert=True)
        await D["notify_employee"](employee_id, "Additional information requested",
                                    "HR has requested your additional employee information.")
        return await get_submission(employee_id)

    @router.get("/admin/additional-info-export")
    async def export_rows(employee_id: Optional[str] = None, status: Optional[str] = None,
                          search: Optional[str] = None,
                          include_sensitive: bool = Query(False),
                          current_user: dict = Depends(get_current_user)):
        from fastapi.responses import Response
        require_any_admin(current_user)
        if include_sensitive and not _reveal_allowed(current_user):
            raise HTTPException(status_code=403,
                                detail="Not permitted to export full Aadhaar/PAN values")
        fields = [f for f in await all_fields() if not f.get("archived")]
        allf = await all_fields()
        q = {"employee_id": employee_id} if employee_id else {}
        subs = await _db()[SUBS].find(q, {"_id": 0}).to_list(5000)
        rows = []
        for s in subs:
            if status and status != "all" and s.get("status") != status:
                continue
            term = (search or "").strip().lower()
            if term and term not in str(s.get("emp_name", "")).lower():
                continue
            s["values"] = await read_values(s, allf, reveal=include_sensitive)
            rows.append(s)
        data = await export_excel(rows, fields, include_sensitive)
        await audit(current_user, "export_sensitive" if include_sensitive else "export",
                    [r["employee_id"] for r in rows],
                    f"{'Full' if include_sensitive else 'Masked'} additional-information export "
                    f"({len(rows)} employee(s))")
        name = f"additional-information-{_now().strftime('%Y%m%d')}.xlsx"
        return Response(content=data,
                        media_type=("application/vnd.openxmlformats-officedocument."
                                    "spreadsheetml.sheet"),
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @router.get("/admin/additional-info-audit")
    async def read_audit(current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        rows = await _db()[AUDIT].find({}, {"_id": 0}).sort("at", -1).to_list(200)
        return {"rows": rows}

    # ---- form builder (configuration)
    @router.get("/admin/additional-info-fields")
    async def list_fields(current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        return {"fields": await all_fields(), "types": list(TYPES),
                "schema_version": await schema_version()}

    @router.post("/admin/additional-info-fields")
    async def create_field(body: dict = Body(...), current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        label = (body.get("label") or "").strip()
        ftype = body.get("type")
        if not label:
            raise HTTPException(status_code=400, detail="A field label is required.")
        if ftype not in TYPES:
            raise HTTPException(status_code=400, detail=f"Unsupported field type '{ftype}'.")
        options = clean_options(body.get("options"), label) if body.get("options") else None
        if ftype == "dropdown" and not [o for o in (options or []) if not o["archived"]]:
            raise HTTPException(status_code=400, detail=(
                f"{label}: a dropdown needs at least one option. Add an option and save again."))
        doc = {"id": str(uuid.uuid4()), "label": label, "type": ftype,
               "required": bool(body.get("required")), "options": options,
               "order": int(body.get("order") or (len(await all_fields()) + 1)),
               "validation": None, "access": body.get("access") or None,
               "active": True, "archived": False, "config_version": 1,
               "created_by_name": current_user.get("full_name"), "created_at": _now().isoformat(),
               "history": [{"action": "created", "by_name": current_user.get("full_name"),
                            "at": _now().isoformat()}]}
        await _db()[FIELDS].insert_one(dict(doc))
        return {"field": shape({k: v for k, v in doc.items() if k != "_id"}),
                "schema_version": await schema_version()}

    @router.put("/admin/additional-info-fields/{field_id}")
    async def update_field(field_id: str, body: dict = Body(...),
                           current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        field = await _db()[FIELDS].find_one({"id": field_id}, {"_id": 0})
        if not field:
            raise HTTPException(status_code=404, detail="Field not found")
        if body.get("config_version") is not None and \
                int(body["config_version"]) != int(field.get("config_version", 1)):
            raise HTTPException(status_code=409, detail=(
                "This field was changed by someone else. Reload the configuration and try again."))
        label = (body.get("label") or field.get("label") or "").strip()
        if "label" in body and not label:
            raise HTTPException(status_code=400, detail="A field label is required.")
        changes = {}
        for key in ("label", "type", "required", "order", "active"):
            if key in body and body[key] != field.get(key):
                changes[key] = body[key].strip() if key == "label" else body[key]
        if "type" in changes and changes["type"] not in TYPES:
            raise HTTPException(status_code=400, detail="Unsupported field type.")

        # Confirmed Aadhaar/PAN safeguards cannot be configured away.
        if _is_sensitive(field):
            why = None
            if changes.get("type") not in (None, "text"):
                why = ("its statutory format validation and encryption only apply to a "
                       "text field")
            elif changes.get("required") is False:
                why = "it is a mandatory field for new joinees"
            elif changes.get("active") is False:
                why = "it is a mandatory field for new joinees"
            if why:
                raise HTTPException(status_code=400, detail=(
                    f"{field.get('label')} is a protected field — {why}. "
                    "The label and the display order can still be changed."))

        # Options are validated and re-saved with their stable ids. They are never
        # dropped when the type changes, so switching away from (and back to) a
        # dropdown keeps the configured options available for reuse.
        new_type = changes.get("type", field.get("type"))
        if "options" in body:
            cleaned = clean_options(body["options"], label)
            if cleaned != field_options(field):
                changes["options"] = cleaned
        else:
            cleaned = field_options(field)
        if new_type == "dropdown" and not [o for o in cleaned if not o["archived"]]:
            raise HTTPException(status_code=400, detail=(
                f"{label}: a dropdown needs at least one option. Add an option and save again."))

        # The security classification and the field identity are never changed here:
        # renaming, retyping or re-ordering a field keeps its `access` and its `id`.
        if not changes:
            return {"field": shape(field), "schema_version": await schema_version(),
                    "unchanged": True}
        changes["config_version"] = int(field.get("config_version", 1)) + 1
        await _db()[FIELDS].update_one({"id": field_id, "config_version": field.get("config_version", 1)},
                                       {"$set": changes,
                                        "$push": {"history": {"action": "updated",
                                                              "changes": list(changes.keys()),
                                                              "by_name": current_user.get("full_name"),
                                                              "at": _now().isoformat()}}})
        return {"field": shape(await _db()[FIELDS].find_one({"id": field_id}, {"_id": 0})),
                "schema_version": await schema_version()}

    @router.delete("/admin/additional-info-fields/{field_id}")
    async def archive_field(field_id: str, current_user: dict = Depends(get_current_user)):
        """Archive (never destroy): employee values and history stay exactly as stored."""
        require_any_admin(current_user)
        existing = await _db()[FIELDS].find_one({"id": field_id}, {"_id": 0})
        if existing and _is_sensitive(existing):
            raise HTTPException(status_code=400, detail=(
                f"{existing.get('label')} is a protected field and cannot be archived — "
                "it is a mandatory field for new joinees."))
        res = await _db()[FIELDS].update_one(
            {"id": field_id}, {"$set": {"archived": True, "active": False,
                                        "archived_by_name": current_user.get("full_name"),
                                        "archived_at": _now().isoformat()},
                               "$inc": {"config_version": 1},
                               "$push": {"history": {"action": "archived",
                                                     "by_name": current_user.get("full_name"),
                                                     "at": _now().isoformat()}}})
        if not res.matched_count:
            raise HTTPException(status_code=404, detail="Field not found")
        return {"archived": True, "field_id": field_id,
                "note": "Existing employee values for this field are retained and remain viewable."}

    @router.post("/admin/additional-info-fields/{field_id}/restore")
    async def restore_field(field_id: str, current_user: dict = Depends(get_current_user)):
        require_any_admin(current_user)
        res = await _db()[FIELDS].update_one(
            {"id": field_id}, {"$set": {"archived": False, "active": True},
                               "$inc": {"config_version": 1},
                               "$push": {"history": {"action": "restored",
                                                     "by_name": current_user.get("full_name"),
                                                     "at": _now().isoformat()}}})
        if not res.matched_count:
            raise HTTPException(status_code=404, detail="Field not found")
        return {"restored": True, "field_id": field_id}

    return router
