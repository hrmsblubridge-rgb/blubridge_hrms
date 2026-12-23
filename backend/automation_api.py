"""HRMS Automation API — Settings → API Key Management + two employee
automation endpoints (create / deactivate).

Design notes
------------
* API keys are operation-scoped (immutable): `employee.create` OR
  `employee.deactivate`. Nothing else is exposed.
* Secrets are shown exactly once at creation/rotation; only a salted SHA-256
  verifier is persisted.
* Both automation endpoints REUSE the existing HRMS handlers
  (`server.create_employee` / `server.deactivate_employee`) so every manual
  validation, audit, onboarding and credential rule stays intact.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import string
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError

from server import (
    api_router, db, get_current_user, log_audit, get_ist_now, hash_password,
    SYSTEM_ROLES, UserRole, EmployeeCreate, EmployeeStatus,
    create_employee as hrms_create_employee,
    deactivate_employee as hrms_deactivate_employee,
    notify_roles,
)

log = logging.getLogger("hrms.automation_api")

OP_CREATE = "employee.create"
OP_DEACTIVATE = "employee.deactivate"
OPERATIONS = (OP_CREATE, OP_DEACTIVATE)

STATUS_ACTIVE = "Active"
STATUS_DISABLED = "Disabled"
STATUS_EXPIRED = "Expired"
STATUS_REVOKED = "Revoked"

MAIN_ADMIN_ROLES = [UserRole.HR]
KEY_PREFIX = "bbk"
RATE_LIMIT_PER_MIN = 120
REISSUE_LIMIT_PER_HOUR = 10

_rate_state: Dict[str, list] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_admin(user: dict):
    if (user or {}).get("role") not in SYSTEM_ROLES:
        raise HTTPException(status_code=403, detail="Admin access required")


# ---------------------------------------------------------------------------
# Key generation / verification
# ---------------------------------------------------------------------------
def _gen_secret() -> str:
    return secrets.token_urlsafe(32)


def _hash_secret(secret: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{secret}".encode()).hexdigest()


def _compose_key(key_id: str, secret: str) -> str:
    return f"{KEY_PREFIX}_{key_id}.{secret}"


def _split_key(raw: str):
    if not raw or not raw.startswith(f"{KEY_PREFIX}_") or "." not in raw:
        return None, None
    body = raw[len(KEY_PREFIX) + 1:]
    key_id, _, secret = body.partition(".")
    return (key_id or None), (secret or None)


def _effective_status(doc: dict) -> str:
    status = doc.get("status")
    if status in (STATUS_REVOKED, STATUS_DISABLED):
        return status
    exp = doc.get("expires_at")
    if exp:
        try:
            if datetime.fromisoformat(exp.replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                return STATUS_EXPIRED
        except Exception:
            pass
    return status or STATUS_DISABLED


def _public_key(doc: dict, base: str = "") -> dict:
    return {
        "id": doc["id"],
        "key_id": doc["key_id"],
        "name": doc.get("name"),
        "description": doc.get("description", ""),
        "operation": doc.get("operation"),
        "status": _effective_status(doc),
        "masked_key": f"{KEY_PREFIX}_{doc['key_id']}.{'•' * 8}{doc.get('secret_tail', '')}",
        "expires_at": doc.get("expires_at"),
        "created_at": doc.get("created_at"),
        "created_by": doc.get("created_by_name"),
        "updated_at": doc.get("updated_at"),
        "last_used_at": doc.get("last_used_at"),
        "rotated_at": doc.get("rotated_at"),
        "revoked_at": doc.get("revoked_at"),
        "usage_count": doc.get("usage_count", 0),
        "api_url": _api_url(doc.get("operation"), base),
        "method": "POST",
    }


# ---------------------------------------------------------------------------
# API URL + documentation (generated from the real contract)
# ---------------------------------------------------------------------------
def _base_url(request: Optional[Request] = None) -> str:
    """Public base URL of THIS backend — env override first, otherwise the
    host the admin is actually talking to (never a hard-coded domain)."""
    import os
    base = os.environ.get("BACKEND_PUBLIC_URL") or ""
    if not base and request is not None:
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        if host:
            base = f"{proto}://{host}"
    return base.rstrip("/")


def _api_path(operation: str) -> str:
    return ("/api/automation/employees/create" if operation == OP_CREATE
            else "/api/automation/employees/deactivate")


def _api_url(operation: str, base: str = "") -> str:
    return f"{base.rstrip('/')}{_api_path(operation)}" if base else _api_path(operation)


CREATE_FIELDS_REQUIRED = [
    ("employee.full_name", "string", "Employee full name", "Arun Kumar"),
    ("employee.official_email", "string (email)", "Official email — unique, used as login identity", "arun@company.com"),
    ("employee.custom_employee_id", "string", "HRMS Employee ID — unique", "BB101"),
    ("employee.date_of_joining", "string (YYYY-MM-DD)", "Date of joining", "2027-01-05"),
    ("employee.designation", "string", "Must exist in Settings → Designations", "Research Associate"),
    ("employee.department", "string", "Department name or id from Settings → Departments", "Research Unit"),
    ("employee.team", "string", "Team name or id from Settings → Teams", "Framework - Parallelism"),
    ("employee.office_location", "string", "Office location name from Settings → Office Locations", "Chennai"),
]
CREATE_FIELDS_OPTIONAL = [
    ("employee.phone_number", "string", "10-digit phone number", "9876543210"),
    ("employee.gender", "string", "Male | Female | Other", "Male"),
    ("employee.date_of_birth", "string (YYYY-MM-DD)", "Date of birth", "1996-04-12"),
    ("employee.employment_type", "string", "Full-Time | Part-Time | Contract | Intern (default Full-Time)", "Full-Time"),
    ("employee.tier_level", "string", "Existing HRMS tier level", "Mid"),
    ("employee.work_location", "string", "Office | Remote | Hybrid (default Office)", "Office"),
    ("employee.shift_type", "string", "Shift name from Settings → Shifts (default General)", "General"),
    ("employee.leave_policy", "string", "Leave policy name (default Standard)", "Standard"),
    ("employee.biometric_id", "string", "Biometric device id — unique", "1042"),
    ("employee.reporting_manager_id", "string", "HRMS employee id of the reporting manager", ""),
    ("employee.confirmation_date", "string (YYYY-MM-DD)", "Paid-leave confirmation date", ""),
]
DEACTIVATE_FIELDS_REQUIRED = [
    ("employee_id", "string", "HRMS Employee ID (custom employee id / emp id)", "BB092"),
    ("action", "string", "Must be exactly \"deactivate\"", "deactivate"),
    ("inactive_type", "string", "Relieved | Terminated", "Relieved"),
    ("relieving_date", "string (YYYY-MM-DD)", "Relieving / last working date", "2026-12-23"),
]
DEACTIVATE_FIELDS_OPTIONAL = [
    ("reason", "string", "Reason recorded in HRMS audit history", "Employee relieved from organization"),
    ("last_day_payable", "boolean", "Mark the relieving day as payable (default false)", "false"),
]

CREATE_SAMPLE = {
    "request_id": "GS-CREATE-000101",
    "employee": {
        "custom_employee_id": "BB101",
        "full_name": "Arun Kumar",
        "official_email": "arun@company.com",
        "phone_number": "9876543210",
        "department": "Research Unit",
        "team": "Framework - Parallelism",
        "designation": "Research Associate",
        "employment_type": "Full-Time",
        "date_of_joining": "2027-01-05",
        "office_location": "Chennai",
    },
}
REISSUE_SAMPLE = {
    "request_id": "GS-REISSUE-000101",
    "action": "reissue_credentials",
    "employee_id": "BB101",
    "official_email": "arun@company.com",
}
DEACTIVATE_SAMPLE = {
    "request_id": "GS-DEACTIVATE-000092",
    "employee_id": "BB092",
    "action": "deactivate",
    "inactive_type": "Relieved",
    "relieving_date": "2026-12-23",
    "reason": "Employee relieved from organization",
}


def build_docs(operation: str, base: str = "") -> dict:
    is_create = operation == OP_CREATE
    doc = {
        "operation": operation,
        "operation_label": "Create Employee" if is_create else "Deactivate Employee",
        "api_url": _api_url(operation, base),
        "method": "POST",
        "headers": {
            "Authorization": "Bearer <API_KEY>",
            "Content-Type": "application/json",
        },
        "authentication": "Bearer token in the Authorization header. The API key is never accepted in the URL or query string.",
        "content_type": "application/json",
        "required_fields": [
            {"field": f, "type": t, "description": d, "example": e}
            for f, t, d, e in (CREATE_FIELDS_REQUIRED if is_create else DEACTIVATE_FIELDS_REQUIRED)
        ] + [{"field": "request_id", "type": "string",
              "description": "Stable unique id of the logical request (idempotency key)",
              "example": CREATE_SAMPLE["request_id"] if is_create else DEACTIVATE_SAMPLE["request_id"]}],
        "optional_fields": [
            {"field": f, "type": t, "description": d, "example": e}
            for f, t, d, e in (CREATE_FIELDS_OPTIONAL if is_create else DEACTIVATE_FIELDS_OPTIONAL)
        ],
        "request_example": CREATE_SAMPLE if is_create else DEACTIVATE_SAMPLE,
        "success_response_example": (
            {
                "success": True,
                "operation": OP_CREATE,
                "request_id": "GS-CREATE-000101",
                "employee_id": "BB101",
                "hrms_id": "6f0b…",
                "username": "arun",
                "temporary_password": "<one-time-generated-secret>",
                "password_change_required": True,
                "credential_delivery": "sent",
                "message": "Employee created successfully",
            } if is_create else {
                "success": True,
                "operation": OP_DEACTIVATE,
                "request_id": "GS-DEACTIVATE-000092",
                "employee_id": "BB092",
                "status": "Inactive",
                "inactive_type": "Relieved",
                "message": "Employee deactivated successfully",
            }
        ),
        "validation_error_example": {
            "success": False,
            "operation": operation,
            "request_id": CREATE_SAMPLE["request_id"] if is_create else DEACTIVATE_SAMPLE["request_id"],
            "error_code": "VALIDATION_ERROR",
            "message": "Required fields are missing or invalid",
            "errors": ({"department": "Department is required",
                        "date_of_joining": "Joining date is required"} if is_create
                       else {"inactive_type": "Inactive type is required (Relieved or Terminated)"}),
        },
        "authentication_error_example": {
            "success": False, "error_code": "INVALID_API_KEY",
            "message": "API key is missing, invalid, expired, disabled or revoked",
        },
        "permission_error_example": {
            "success": False, "error_code": "OPERATION_NOT_PERMITTED",
            "message": f"This API key is not permitted to perform {operation}",
        },
        "idempotency": {
            "header_or_field": "request_id (body)",
            "same_request_same_payload": "Returns the first recorded result; the operation is NOT executed again and no new temporary password is generated.",
            "same_request_different_payload": "HTTP 409 IDEMPOTENCY_CONFLICT — nothing is modified.",
            "concurrent_duplicates": "HTTP 409 REQUEST_IN_PROGRESS while the first request is still running.",
        },
        "status_codes": {
            "200": "Operation succeeded",
            "401": "Missing / invalid / expired / disabled / revoked API key",
            "403": "Authenticated key is not allowed to perform this operation",
            "404": "Employee not found (deactivate / reissue)",
            "409": "Duplicate or conflicting request (idempotency, identity conflict)",
            "422": "Validation error — no data was written",
            "429": "Rate limit exceeded",
            "502": "Operation succeeded but credential email delivery failed (see credential_delivery)",
        },
    }
    if is_create:
        doc["additional_actions"] = {
            "reissue_credentials": {
                "description": "Issues a NEW temporary password for an existing ACTIVE employee. Requires an explicit action field.",
                "request_example": REISSUE_SAMPLE,
            }
        }
    return doc


def build_openapi(doc_key: dict, base: str = "") -> dict:
    operation = doc_key["operation"]
    docs = build_docs(operation, base)
    return {
        "openapi": "3.0.3",
        "info": {
            "title": f"BluBridge HRMS — {docs['operation_label']} Automation API",
            "version": "1.0.0",
            "description": f"Operation-scoped automation endpoint for {operation}. "
                           "Authenticate with the API key issued in HRMS → Settings → API Key Management.",
        },
        "servers": [{"url": base or "/"}],
        "components": {
            "securitySchemes": {
                "ApiKeyBearer": {"type": "http", "scheme": "bearer", "bearerFormat": "HRMS-API-KEY"}
            }
        },
        "security": [{"ApiKeyBearer": []}],
        "paths": {
            _api_path(operation): {
                "post": {
                    "summary": docs["operation_label"],
                    "operationId": operation.replace(".", "_"),
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"example": docs["request_example"]}},
                    },
                    "responses": {
                        code: {"description": desc}
                        for code, desc in docs["status_codes"].items()
                    },
                }
            }
        },
        "x-hrms-documentation": docs,
    }


# ---------------------------------------------------------------------------
# Indexes
# ---------------------------------------------------------------------------
_indexes_ready = False


async def _ensure_indexes():
    global _indexes_ready
    if _indexes_ready:
        return
    try:
        await db.api_keys.create_index([("key_id", ASCENDING)], unique=True)
        await db.api_key_usage.create_index([("created_at", ASCENDING)])
        await db.automation_idempotency.create_index(
            [("key_id", ASCENDING), ("request_id", ASCENDING)], unique=True)
        await db.automation_notifications.create_index(
            [("fingerprint", ASCENDING)], unique=True)
        _indexes_ready = True
    except Exception as e:  # pragma: no cover
        log.warning("automation index setup: %s", e)


# ---------------------------------------------------------------------------
# API key authentication (automation endpoints)
# ---------------------------------------------------------------------------
def _err(status: int, code: str, message: str, extra: dict | None = None):
    body = {"success": False, "error_code": code, "message": message}
    if extra:
        body.update(extra)
    return HTTPException(status_code=status, detail=body)


async def _record_usage(key_doc: Optional[dict], *, requested_operation: str,
                        result: str, http_status: int, request_id: str = "",
                        target_employee_id: str = "", failure_reason: str = ""):
    await db.api_key_usage.insert_one({
        "id": secrets.token_hex(12),
        "created_at": _now_iso(),
        "api_key_id": (key_doc or {}).get("id"),
        "key_id": (key_doc or {}).get("key_id", "unknown"),
        "api_key_name": (key_doc or {}).get("name", "Unknown key"),
        "allowed_operation": (key_doc or {}).get("operation"),
        "requested_operation": requested_operation,
        "target_employee_id": target_employee_id,
        "request_id": request_id,
        "result": result,
        "http_status": http_status,
        "failure_reason": failure_reason,
    })
    if key_doc:
        await db.api_keys.update_one(
            {"id": key_doc["id"]},
            {"$set": {"last_used_at": _now_iso()}, "$inc": {"usage_count": 1}},
        )


def _rate_ok(key_id: str, limit: int, window: int) -> bool:
    now = time.time()
    bucket = [t for t in _rate_state.get(key_id, []) if now - t < window]
    if len(bucket) >= limit:
        _rate_state[key_id] = bucket
        return False
    bucket.append(now)
    _rate_state[key_id] = bucket
    return True


async def authenticate_key(request: Request, operation: str) -> dict:
    await _ensure_indexes()
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        await _record_usage(None, requested_operation=operation, result="denied",
                            http_status=401, failure_reason="Missing Authorization header")
        raise _err(401, "INVALID_API_KEY", "Authorization: Bearer <API_KEY> header is required")

    key_id, secret = _split_key(auth.split(" ", 1)[1].strip())
    if not key_id or not secret:
        await _record_usage(None, requested_operation=operation, result="denied",
                            http_status=401, failure_reason="Malformed API key")
        raise _err(401, "INVALID_API_KEY", "API key is missing or invalid")

    doc = await db.api_keys.find_one({"key_id": key_id}, {"_id": 0})
    if not doc or doc.get("archived"):
        await _record_usage(None, requested_operation=operation, result="denied",
                            http_status=401, failure_reason="Unknown API key")
        raise _err(401, "INVALID_API_KEY", "API key is missing or invalid")

    if not hmac.compare_digest(_hash_secret(secret, doc.get("salt", "")), doc.get("secret_hash", "")):
        await _record_usage(doc, requested_operation=operation, result="denied",
                            http_status=401, failure_reason="Secret mismatch")
        raise _err(401, "INVALID_API_KEY", "API key is missing or invalid")

    status = _effective_status(doc)
    if status != STATUS_ACTIVE:
        await _record_usage(doc, requested_operation=operation, result="denied",
                            http_status=401, failure_reason=f"Key status: {status}")
        raise _err(401, "INVALID_API_KEY", f"API key is {status.lower()}")

    if doc.get("operation") != operation:
        await _record_usage(doc, requested_operation=operation, result="denied",
                            http_status=403, failure_reason="Operation not permitted for this key")
        raise _err(403, "OPERATION_NOT_PERMITTED",
                   f"This API key is not permitted to perform {operation}")

    if not _rate_ok(key_id, RATE_LIMIT_PER_MIN, 60):
        await _record_usage(doc, requested_operation=operation, result="denied",
                            http_status=429, failure_reason="Rate limit exceeded")
        raise _err(429, "RATE_LIMIT_EXCEEDED", "Too many requests — slow down and retry")

    return doc


# ---------------------------------------------------------------------------
# Main-Admin failure notifications (deduplicated)
# ---------------------------------------------------------------------------
async def _notify_admin_failure(*, event: str, operation: str, reason: str,
                                request_id: str, employee_label: str = "",
                                official_email: str = ""):
    fingerprint = hashlib.sha256(
        f"{request_id}|{event}|{operation}|{reason}".encode()).hexdigest()
    try:
        await db.automation_notifications.insert_one(
            {"fingerprint": fingerprint, "created_at": _now_iso(),
             "event": event, "operation": operation, "request_id": request_id,
             "reason": reason})
    except DuplicateKeyError:
        return  # identical failure already notified
    lines = [
        f"Operation: {operation}",
        f"Employee: {employee_label or 'N/A'}",
    ]
    if official_email:
        lines.append(f"Official Email: {official_email}")
    lines += [
        "Source: API Automation",
        f"Reason: {reason}",
        f"Date/Time: {get_ist_now().strftime('%d-%m-%Y %I:%M %p')}",
        f"Request ID: {request_id or 'N/A'}",
        "Action Required: Correct the source data and retry.",
    ]
    try:
        await notify_roles(MAIN_ADMIN_ROLES, event, "\n".join(lines), "error", "/settings")
    except Exception as e:  # pragma: no cover
        log.warning("automation failure notification not delivered: %s", e)


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------
def _payload_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


async def _claim_request(key_doc: dict, operation: str, request_id: str, payload: dict):
    """Returns (claim_doc, stored_response). stored_response set => replay."""
    phash = _payload_hash(payload)
    try:
        await db.automation_idempotency.insert_one({
            "id": secrets.token_hex(12),
            "key_id": key_doc["key_id"],
            "request_id": request_id,
            "operation": operation,
            "payload_hash": phash,
            "state": "in_progress",
            "created_at": _now_iso(),
        })
        return {"request_id": request_id, "payload_hash": phash}, None
    except DuplicateKeyError:
        prev = await db.automation_idempotency.find_one(
            {"key_id": key_doc["key_id"], "request_id": request_id}, {"_id": 0})
        if prev and prev.get("payload_hash") != phash:
            raise _err(409, "IDEMPOTENCY_CONFLICT",
                       "This request_id was already used with a different payload",
                       {"request_id": request_id})
        if prev and prev.get("state") == "in_progress":
            raise _err(409, "REQUEST_IN_PROGRESS",
                       "A request with this request_id is already being processed",
                       {"request_id": request_id})
        if prev and prev.get("state") == "failed":
            # a previously failed attempt may be retried with the same payload
            await db.automation_idempotency.update_one(
                {"key_id": key_doc["key_id"], "request_id": request_id},
                {"$set": {"state": "in_progress", "updated_at": _now_iso()}})
            return {"request_id": request_id, "payload_hash": phash}, None
        return None, (prev or {}).get("response")


async def _finish_request(key_doc: dict, request_id: str, state: str, response: dict | None):
    safe = dict(response or {})
    safe.pop("temporary_password", None)
    safe["replayed"] = True
    await db.automation_idempotency.update_one(
        {"key_id": key_doc["key_id"], "request_id": request_id},
        {"$set": {"state": state, "response": safe, "updated_at": _now_iso()}},
    )


# ---------------------------------------------------------------------------
# Payload normalisation / validation
# ---------------------------------------------------------------------------
_ALIASES = {
    "name": "full_name", "employee_name": "full_name", "full_name": "full_name",
    "email": "official_email", "official_email": "official_email",
    "phone": "phone_number", "mobile": "phone_number", "phone_number": "phone_number",
    "employee_id": "custom_employee_id", "custom_employee_id": "custom_employee_id",
    "emp_id": "custom_employee_id",
    "joining_date": "date_of_joining", "date_of_joining": "date_of_joining",
    "department": "department", "department_id": "department", "department_name": "department",
    "team": "team", "team_id": "team", "team_name": "team",
    "designation": "designation", "employment_type": "employment_type",
    "office_location": "office_location", "work_location": "work_location",
    "gender": "gender", "date_of_birth": "date_of_birth", "dob": "date_of_birth",
    "shift_type": "shift_type", "leave_policy": "leave_policy",
    "tier_level": "tier_level", "biometric_id": "biometric_id",
    "reporting_manager_id": "reporting_manager_id",
    "confirmation_date": "confirmation_date",
}
_REQUIRED_CREATE = {
    "full_name": "Employee name is required",
    "official_email": "Official email is required",
    "custom_employee_id": "Employee ID is required",
    "date_of_joining": "Joining date is required",
    "designation": "Designation is required",
    "department": "Department is required",
    "team": "Team is required",
    "office_location": "Office location is required",
}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _normalize_employee_payload(raw: dict) -> dict:
    out: Dict[str, Any] = {}
    for k, v in (raw or {}).items():
        key = _ALIASES.get(str(k).strip().lower())
        if key and v is not None:
            out[key] = v.strip() if isinstance(v, str) else v
    return out


async def _resolve_master(collection, value) -> Optional[dict]:
    if value in (None, ""):
        return None
    val = str(value).strip()
    doc = await collection.find_one({"id": val}, {"_id": 0})
    if doc:
        return doc
    return await collection.find_one(
        {"name": {"$regex": f"^{re.escape(val)}$", "$options": "i"}}, {"_id": 0})


async def _validate_create(emp: dict) -> Dict[str, str]:
    errors: Dict[str, str] = {}
    for field, msg in _REQUIRED_CREATE.items():
        if not str(emp.get(field) or "").strip():
            errors[field] = msg
    if emp.get("official_email") and not _EMAIL_RE.match(str(emp["official_email"]).strip()):
        errors["official_email"] = "Official email is not a valid email address"
    for dfield in ("date_of_joining", "date_of_birth", "confirmation_date"):
        if emp.get(dfield) and not _DATE_RE.match(str(emp[dfield])):
            errors[dfield] = f"{dfield} must use the YYYY-MM-DD format"

    dept = await _resolve_master(db.departments, emp.get("department"))
    if emp.get("department") and not dept:
        errors["department"] = f"Department '{emp['department']}' does not exist in HRMS"
    team = await _resolve_master(db.teams, emp.get("team"))
    if emp.get("team") and not team:
        errors["team"] = f"Team '{emp['team']}' does not exist in HRMS"
    if dept and team and team.get("department") and \
            str(team["department"]).strip().lower() != str(dept["name"]).strip().lower():
        errors["team"] = (f"Team '{team['name']}' belongs to department "
                          f"'{team['department']}', not '{dept['name']}'")
    if dept:
        emp["department"] = dept["name"]
    if team:
        emp["team"] = team["name"]

    desig = await _resolve_master(db.designations, emp.get("designation"))
    if desig:
        emp["designation"] = desig["name"]
    loc = await _resolve_master(db.office_locations, emp.get("office_location"))
    if loc:
        emp["office_location"] = loc["name"]
    return errors


def _generate_temp_password(emp: dict) -> str:
    alphabet = string.ascii_letters + string.digits
    return "Hrms@" + "".join(secrets.choice(alphabet) for _ in range(8))


class _BodyShim:
    """Minimal Request stand-in for reusing server.deactivate_employee."""

    def __init__(self, body: dict):
        self._body = body

    async def json(self):
        return self._body


def _api_actor(key_doc: dict) -> dict:
    return {
        "id": f"api_key:{key_doc['key_id']}",
        "username": f"api:{key_doc.get('name', key_doc['key_id'])}",
        "role": UserRole.HR,
        "employee_id": None,
    }


# ===========================================================================
#  Settings → API Key Management (admin)
# ===========================================================================
class ApiKeyCreate(BaseModel):
    name: str
    description: Optional[str] = ""
    operation: str
    expires_in_days: Optional[int] = None


class ApiKeyUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


@api_router.get("/settings/api-keys")
async def list_api_keys(request: Request, current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    await _ensure_indexes()
    docs = await db.api_keys.find({"archived": {"$ne": True}}, {"_id": 0}) \
        .sort("created_at", -1).to_list(500)
    base = _base_url(request)
    return {"keys": [_public_key(d, base) for d in docs]}


@api_router.post("/settings/api-keys")
async def create_api_key(data: ApiKeyCreate, request: Request,
                         current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    await _ensure_indexes()
    if data.operation not in OPERATIONS:
        raise HTTPException(status_code=400, detail="Allowed Operation must be employee.create or employee.deactivate")
    name = (data.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="API Key Name is required")

    key_id = secrets.token_hex(8)
    secret = _gen_secret()
    salt = secrets.token_hex(8)
    expires_at = None
    if data.expires_in_days and int(data.expires_in_days) > 0:
        expires_at = (datetime.now(timezone.utc) + timedelta(days=int(data.expires_in_days))).isoformat()

    doc = {
        "id": secrets.token_hex(12),
        "key_id": key_id,
        "name": name,
        "description": (data.description or "").strip(),
        "operation": data.operation,          # IMMUTABLE
        "status": STATUS_ACTIVE,
        "salt": salt,
        "secret_hash": _hash_secret(secret, salt),
        "secret_tail": secret[-4:],
        "expires_at": expires_at,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "created_by": current_user.get("id"),
        "created_by_name": current_user.get("username") or current_user.get("name"),
        "usage_count": 0,
        "archived": False,
        "history": [{"action": "created", "at": _now_iso(), "by": current_user.get("username")}],
    }
    await db.api_keys.insert_one(doc.copy())
    await log_audit(current_user["id"], "create", "api_key", doc["id"],
                    f"Created API key '{name}' for {data.operation}")
    base = _base_url(request)
    return {
        "key": _public_key(doc, base),
        "api_key": _compose_key(key_id, secret),   # shown ONCE
        "documentation": build_docs(data.operation, base),
    }


@api_router.get("/settings/api-keys/{key_pk}")
async def get_api_key(key_pk: str, request: Request,
                      current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    doc = await db.api_keys.find_one({"id": key_pk, "archived": {"$ne": True}}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="API key not found")
    base = _base_url(request)
    return {"key": _public_key(doc, base), "documentation": build_docs(doc["operation"], base),
            "history": doc.get("history", [])}


@api_router.put("/settings/api-keys/{key_pk}")
async def update_api_key(key_pk: str, data: ApiKeyUpdate, request: Request,
                         current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    doc = await db.api_keys.find_one({"id": key_pk, "archived": {"$ne": True}}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="API key not found")
    update = {"updated_at": _now_iso()}
    if data.name is not None:
        if not data.name.strip():
            raise HTTPException(status_code=400, detail="API Key Name is required")
        update["name"] = data.name.strip()
    if data.description is not None:
        update["description"] = data.description.strip()
    await db.api_keys.update_one({"id": key_pk}, {
        "$set": update,
        "$push": {"history": {"action": "edited", "at": _now_iso(),
                              "by": current_user.get("username")}},
    })
    await log_audit(current_user["id"], "update", "api_key", key_pk, "Updated API key metadata")
    doc.update(update)
    return {"key": _public_key(doc, _base_url(request))}


async def _lifecycle(key_pk: str, action: str, current_user: dict, base: str = ""):
    doc = await db.api_keys.find_one({"id": key_pk, "archived": {"$ne": True}}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="API key not found")
    status = _effective_status(doc)
    update: Dict[str, Any] = {"updated_at": _now_iso()}
    extra: Dict[str, Any] = {}

    if action == "disable":
        if status == STATUS_REVOKED:
            raise HTTPException(status_code=400, detail="A revoked key cannot be modified")
        update["status"] = STATUS_DISABLED
    elif action == "reactivate":
        if doc.get("status") != STATUS_DISABLED:
            raise HTTPException(status_code=400, detail="Only administratively disabled keys can be reactivated")
        if status == STATUS_EXPIRED:
            raise HTTPException(status_code=400, detail="This key has expired — rotate it instead")
        update["status"] = STATUS_ACTIVE
    elif action == "revoke":
        update["status"] = STATUS_REVOKED
        update["revoked_at"] = _now_iso()
    elif action == "rotate":
        if status == STATUS_REVOKED:
            raise HTTPException(status_code=400, detail="A revoked key cannot be rotated")
        secret = _gen_secret()
        salt = secrets.token_hex(8)
        update.update({"salt": salt, "secret_hash": _hash_secret(secret, salt),
                       "secret_tail": secret[-4:], "status": STATUS_ACTIVE,
                       "rotated_at": _now_iso()})
        extra["api_key"] = _compose_key(doc["key_id"], secret)
    elif action == "archive":
        update["archived"] = True
        if doc.get("status") != STATUS_REVOKED:
            update["status"] = STATUS_REVOKED
            update["revoked_at"] = _now_iso()
    else:  # pragma: no cover
        raise HTTPException(status_code=400, detail="Unsupported action")

    await db.api_keys.update_one({"id": key_pk}, {
        "$set": update,
        "$push": {"history": {"action": action, "at": _now_iso(),
                              "by": current_user.get("username")}},
    })
    await log_audit(current_user["id"], action, "api_key", key_pk,
                    f"API key '{doc.get('name')}' {action}")
    doc.update(update)
    return {"key": _public_key(doc, base), **extra}


@api_router.post("/settings/api-keys/{key_pk}/disable")
async def disable_api_key(key_pk: str, request: Request,
                         current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    return await _lifecycle(key_pk, "disable", current_user, _base_url(request))


@api_router.post("/settings/api-keys/{key_pk}/reactivate")
async def reactivate_api_key(key_pk: str, request: Request,
                         current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    return await _lifecycle(key_pk, "reactivate", current_user, _base_url(request))


@api_router.post("/settings/api-keys/{key_pk}/rotate")
async def rotate_api_key(key_pk: str, request: Request,
                         current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    return await _lifecycle(key_pk, "rotate", current_user, _base_url(request))


@api_router.post("/settings/api-keys/{key_pk}/revoke")
async def revoke_api_key(key_pk: str, request: Request,
                         current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    return await _lifecycle(key_pk, "revoke", current_user, _base_url(request))


@api_router.delete("/settings/api-keys/{key_pk}")
async def archive_api_key(key_pk: str, request: Request,
                          current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    return await _lifecycle(key_pk, "archive", current_user, _base_url(request))


@api_router.get("/settings/api-keys/{key_pk}/usage")
async def api_key_usage(key_pk: str, limit: int = 100,
                        current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    doc = await db.api_keys.find_one({"id": key_pk, "archived": {"$ne": True}}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="API key not found")
    rows = await db.api_key_usage.find({"api_key_id": key_pk}, {"_id": 0}) \
        .sort("created_at", -1).to_list(min(max(limit, 1), 500))
    return {"usage": rows, "last_used_at": doc.get("last_used_at"),
            "usage_count": doc.get("usage_count", 0)}


@api_router.get("/settings/api-keys/{key_pk}/documentation")
async def api_key_documentation(key_pk: str, request: Request, download: bool = False,
                                current_user: dict = Depends(get_current_user)):
    _require_admin(current_user)
    doc = await db.api_keys.find_one({"id": key_pk, "archived": {"$ne": True}}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="API key not found")
    spec = build_openapi(doc, _base_url(request))
    if download:
        fname = f"hrms-{doc['operation'].replace('.', '-')}-api.json"
        return Response(
            content=json.dumps(spec, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{fname}"',
                     "Cache-Control": "no-store"},
        )
    return spec


# ===========================================================================
#  Automation endpoint — CREATE EMPLOYEE / REISSUE CREDENTIALS
# ===========================================================================
def _as_response(exc: HTTPException):
    """Automation endpoints answer with the documented body, not {"detail": …}."""
    if isinstance(exc.detail, dict):
        return JSONResponse(status_code=exc.status_code, content=exc.detail)
    return JSONResponse(status_code=exc.status_code,
                        content={"success": False, "error_code": "OPERATION_FAILED",
                                 "message": str(exc.detail)})


@api_router.post("/automation/employees/create")
async def automation_create_employee(request: Request):
    try:
        return await _automation_create(request)
    except HTTPException as exc:
        return _as_response(exc)


async def _automation_create(request: Request):
    key_doc = await authenticate_key(request, OP_CREATE)
    try:
        payload = await request.json()
    except Exception:
        raise _err(422, "VALIDATION_ERROR", "Request body must be valid JSON")
    if not isinstance(payload, dict):
        raise _err(422, "VALIDATION_ERROR", "Request body must be a JSON object")

    request_id = str(payload.get("request_id") or "").strip()
    action = str(payload.get("action") or "create").strip().lower()
    if not request_id:
        await _record_usage(key_doc, requested_operation=OP_CREATE, result="failed",
                            http_status=422, failure_reason="request_id missing")
        raise _err(422, "VALIDATION_ERROR", "Required fields are missing or invalid",
                   {"operation": OP_CREATE, "errors": {"request_id": "request_id is required"}})

    claim, replay = await _claim_request(key_doc, OP_CREATE, request_id, payload)
    if replay is not None:
        await _record_usage(key_doc, requested_operation=OP_CREATE, result="replayed",
                            http_status=200, request_id=request_id,
                            target_employee_id=str(replay.get("employee_id", "")))
        return replay

    try:
        if action == "reissue_credentials":
            result = await _do_reissue(key_doc, payload, request_id)
        elif action in ("create", "create_employee"):
            result = await _do_create(key_doc, payload, request_id)
        else:
            raise _err(422, "VALIDATION_ERROR", "Unsupported action",
                       {"operation": OP_CREATE,
                        "errors": {"action": "action must be 'create' or 'reissue_credentials'"}})
    except HTTPException as exc:
        await _finish_request(key_doc, request_id, "failed", None)
        raise
    await _finish_request(key_doc, request_id, "completed", result)
    return result


async def _do_create(key_doc: dict, payload: dict, request_id: str) -> dict:
    emp_in = _normalize_employee_payload(payload.get("employee") or payload)
    errors = await _validate_create(emp_in)
    label = f"{emp_in.get('custom_employee_id', '')} — {emp_in.get('full_name', 'Unknown')}".strip(" —")
    if errors:
        await _record_usage(key_doc, requested_operation=OP_CREATE, result="failed",
                            http_status=422, request_id=request_id,
                            target_employee_id=str(emp_in.get("custom_employee_id", "")),
                            failure_reason="; ".join(f"{k}: {v}" for k, v in errors.items()))
        await _notify_admin_failure(
            event="Employee Creation Automation Failed", operation=OP_CREATE,
            reason="; ".join(errors.values()), request_id=request_id,
            employee_label=label, official_email=str(emp_in.get("official_email", "")))
        raise _err(422, "VALIDATION_ERROR", "Required employee fields are missing or invalid",
                   {"operation": OP_CREATE, "request_id": request_id, "errors": errors})

    email = str(emp_in["official_email"]).strip().lower()
    emp_in["official_email"] = email
    cid = str(emp_in["custom_employee_id"]).strip()

    existing = await db.employees.find_one(
        {"official_email": {"$regex": f"^{re.escape(email)}$", "$options": "i"},
         "is_deleted": {"$ne": True}}, {"_id": 0})

    if existing:
        existing_cid = str(existing.get("custom_employee_id") or "").strip()
        if existing_cid and existing_cid.lower() != cid.lower():
            await _record_usage(key_doc, requested_operation=OP_CREATE, result="failed",
                                http_status=409, request_id=request_id, target_employee_id=cid,
                                failure_reason="Email matches a different Employee ID")
            await _notify_admin_failure(
                event="Employee Identity Conflict (API Automation)", operation=OP_CREATE,
                reason=f"Email {email} already belongs to Employee ID {existing_cid}, "
                       f"but the request specified {cid}. No record was modified.",
                request_id=request_id, employee_label=label, official_email=email)
            raise _err(409, "EMPLOYEE_IDENTITY_CONFLICT",
                       "Official email already belongs to a different Employee ID",
                       {"operation": OP_CREATE, "request_id": request_id,
                        "existing_employee_id": existing_cid})
        if existing.get("employee_status") != EmployeeStatus.ACTIVE:
            await _record_usage(key_doc, requested_operation=OP_CREATE, result="failed",
                                http_status=409, request_id=request_id, target_employee_id=cid,
                                failure_reason="Employee exists but is inactive/relieved")
            await _notify_admin_failure(
                event="Employee Creation Automation Failed", operation=OP_CREATE,
                reason=f"{email} belongs to an inactive/relieved employee. "
                       "Reactivation and credential reset are not permitted through the API.",
                request_id=request_id, employee_label=label, official_email=email)
            raise _err(409, "EMPLOYEE_INACTIVE",
                       "An inactive/relieved employee already uses this official email. "
                       "Reactivation is not permitted through the API.",
                       {"operation": OP_CREATE, "request_id": request_id,
                        "employee_id": existing_cid or cid})
        # Active duplicate — never silently reset credentials
        await _record_usage(key_doc, requested_operation=OP_CREATE, result="duplicate",
                            http_status=409, request_id=request_id, target_employee_id=cid,
                            failure_reason="Employee already exists (active)")
        raise _err(409, "EMPLOYEE_ALREADY_EXISTS",
                   "An active employee already exists with this official email. "
                   "Use action 'reissue_credentials' to issue a new temporary password.",
                   {"operation": OP_CREATE, "request_id": request_id,
                    "employee_id": existing_cid or cid})

    try:
        model = EmployeeCreate(**emp_in)
    except Exception as exc:
        await _record_usage(key_doc, requested_operation=OP_CREATE, result="failed",
                            http_status=422, request_id=request_id, target_employee_id=cid,
                            failure_reason=str(exc)[:300])
        await _notify_admin_failure(
            event="Employee Creation Automation Failed", operation=OP_CREATE,
            reason=f"Invalid employee information: {str(exc)[:200]}",
            request_id=request_id, employee_label=label, official_email=email)
        raise _err(422, "VALIDATION_ERROR", "Invalid employee information",
                   {"operation": OP_CREATE, "request_id": request_id,
                    "errors": {"employee": str(exc)[:300]}})

    actor = _api_actor(key_doc)
    deferred = BackgroundTasks()   # collected, never executed — we deliver inline below
    try:
        created = await hrms_create_employee(model, deferred, current_user=actor)
    except HTTPException as exc:
        reason = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail)
        await _record_usage(key_doc, requested_operation=OP_CREATE, result="failed",
                            http_status=exc.status_code, request_id=request_id,
                            target_employee_id=cid, failure_reason=str(reason)[:300])
        await _notify_admin_failure(
            event="Employee Creation Automation Failed", operation=OP_CREATE,
            reason=str(reason)[:300], request_id=request_id,
            employee_label=label, official_email=email)
        raise _err(422 if exc.status_code == 400 else exc.status_code,
                   "VALIDATION_ERROR" if exc.status_code == 400 else "OPERATION_FAILED",
                   str(reason), {"operation": OP_CREATE, "request_id": request_id})

    hrms_id = created.get("id")
    username = created.get("username")
    temp_password = created.get("temp_password")
    delivery = "not_applicable"
    if username and temp_password:
        from credential_email import deliver_credential_email
        try:
            ok = await deliver_credential_email(
                hrms_id, username=username, password=temp_password,
                force=True, triggered_by=actor["id"])
        except Exception as e:  # pragma: no cover
            ok = False
            log.warning("[automation] credential email error: %s", e)
        delivery = "sent" if ok else "failed"
        if not ok:
            await _notify_admin_failure(
                event="Credential Email Delivery Failed (API Automation)", operation=OP_CREATE,
                reason=f"Employee {cid} was created but the credential email to {email} failed. "
                       "Use Resend Credentials in the Employee module.",
                request_id=request_id, employee_label=label, official_email=email)

    await db.users.update_many({"employee_id": hrms_id}, {"$set": {"is_first_login": True}})
    await _record_usage(key_doc, requested_operation=OP_CREATE, result="success",
                        http_status=200, request_id=request_id, target_employee_id=cid)
    return {
        "success": True,
        "operation": OP_CREATE,
        "request_id": request_id,
        "employee_id": created.get("custom_employee_id") or cid,
        "hrms_id": hrms_id,
        "username": username,
        "temporary_password": temp_password,
        "password_change_required": True,
        "credential_delivery": delivery,
        "message": "Employee created successfully",
    }


async def _do_reissue(key_doc: dict, payload: dict, request_id: str) -> dict:
    emp_ref = str(payload.get("employee_id") or "").strip()
    email = str(payload.get("official_email") or "").strip().lower()
    errors = {}
    if not emp_ref:
        errors["employee_id"] = "Employee ID is required"
    if not email:
        errors["official_email"] = "Official email is required for identity verification"
    if errors:
        await _record_usage(key_doc, requested_operation="employee.reissue_credentials",
                            result="failed", http_status=422, request_id=request_id,
                            failure_reason="; ".join(errors.values()))
        raise _err(422, "VALIDATION_ERROR", "Required fields are missing or invalid",
                   {"operation": OP_CREATE, "request_id": request_id, "errors": errors})

    if not _rate_ok(f"reissue:{key_doc['key_id']}", REISSUE_LIMIT_PER_HOUR, 3600):
        await _record_usage(key_doc, requested_operation="employee.reissue_credentials",
                            result="denied", http_status=429, request_id=request_id,
                            target_employee_id=emp_ref, failure_reason="Reissue rate limit")
        raise _err(429, "RATE_LIMIT_EXCEEDED",
                   "Credential reissue rate limit reached — try again later")

    emp = await _find_employee(emp_ref)
    if not emp:
        await _record_usage(key_doc, requested_operation="employee.reissue_credentials",
                            result="failed", http_status=404, request_id=request_id,
                            target_employee_id=emp_ref, failure_reason="Employee not found")
        await _notify_admin_failure(
            event="Credential Reissue Failed (API Automation)", operation=OP_CREATE,
            reason=f"Employee ID {emp_ref} was not found.", request_id=request_id,
            employee_label=emp_ref, official_email=email)
        raise _err(404, "EMPLOYEE_NOT_FOUND", f"Employee '{emp_ref}' was not found",
                   {"operation": OP_CREATE, "request_id": request_id})

    label = f"{emp.get('custom_employee_id', '')} — {emp.get('full_name', '')}".strip(" —")
    if str(emp.get("official_email") or "").strip().lower() != email:
        await _record_usage(key_doc, requested_operation="employee.reissue_credentials",
                            result="failed", http_status=409, request_id=request_id,
                            target_employee_id=emp_ref, failure_reason="Email/ID mismatch")
        await _notify_admin_failure(
            event="Employee Identity Conflict (API Automation)", operation=OP_CREATE,
            reason=f"Official email does not match the HRMS record for {emp_ref}.",
            request_id=request_id, employee_label=label, official_email=email)
        raise _err(409, "EMPLOYEE_IDENTITY_CONFLICT",
                   "Official email does not match the HRMS record for this Employee ID",
                   {"operation": OP_CREATE, "request_id": request_id})

    if emp.get("employee_status") != EmployeeStatus.ACTIVE:
        await _record_usage(key_doc, requested_operation="employee.reissue_credentials",
                            result="failed", http_status=409, request_id=request_id,
                            target_employee_id=emp_ref, failure_reason="Employee is not active")
        await _notify_admin_failure(
            event="Credential Reissue Denied (API Automation)", operation=OP_CREATE,
            reason=f"{label} is not Active — credential reissue is not permitted.",
            request_id=request_id, employee_label=label, official_email=email)
        raise _err(409, "EMPLOYEE_INACTIVE",
                   "Credential reissue is only permitted for Active employees",
                   {"operation": OP_CREATE, "request_id": request_id})

    user = await db.users.find_one({"employee_id": emp["id"]}, {"_id": 0})
    if not user:
        await _record_usage(key_doc, requested_operation="employee.reissue_credentials",
                            result="failed", http_status=409, request_id=request_id,
                            target_employee_id=emp_ref, failure_reason="No login account")
        await _notify_admin_failure(
            event="Credential Reissue Failed (API Automation)", operation=OP_CREATE,
            reason=f"{label} has no HRMS login account.", request_id=request_id,
            employee_label=label, official_email=email)
        raise _err(409, "NO_LOGIN_ACCOUNT", "This employee has no HRMS login account",
                   {"operation": OP_CREATE, "request_id": request_id})

    new_password = _generate_temp_password(emp)
    await db.users.update_one({"id": user["id"]}, {"$set": {
        "password_hash": hash_password(new_password),
        "is_first_login": True,
        "password_reset_at": _now_iso(),
        "password_reset_by": _api_actor(key_doc)["username"],
    }})
    await db.employees.update_one({"id": emp["id"]}, {"$set": {
        "credential_email_status": "pending", "credential_email_last_error": ""}})

    from credential_email import deliver_credential_email
    try:
        ok = await deliver_credential_email(
            emp["id"], username=user["username"], password=new_password,
            force=True, triggered_by=_api_actor(key_doc)["id"])
    except Exception as e:  # pragma: no cover
        ok = False
        log.warning("[automation] reissue email error: %s", e)
    if not ok:
        await _notify_admin_failure(
            event="Credential Email Delivery Failed (API Automation)", operation=OP_CREATE,
            reason=f"Temporary password for {label} could not be emailed to {email}.",
            request_id=request_id, employee_label=label, official_email=email)

    await log_audit(_api_actor(key_doc)["id"], "credential_reissue", "employee", emp["id"],
                    f"API automation credential reissue for {label} (request {request_id})")
    await _record_usage(key_doc, requested_operation="employee.reissue_credentials",
                        result="success", http_status=200, request_id=request_id,
                        target_employee_id=emp_ref)
    return {
        "success": True,
        "operation": OP_CREATE,
        "action": "reissue_credentials",
        "request_id": request_id,
        "employee_id": emp.get("custom_employee_id") or emp_ref,
        "hrms_id": emp["id"],
        "username": user["username"],
        "temporary_password": new_password,
        "password_change_required": True,
        "credential_delivery": "sent" if ok else "failed",
        "message": "Temporary password reissued successfully",
    }


async def _find_employee(ref: str) -> Optional[dict]:
    ref = str(ref).strip()
    if not ref:
        return None
    for query in (
        {"custom_employee_id": {"$regex": f"^{re.escape(ref)}$", "$options": "i"}},
        {"emp_id": {"$regex": f"^{re.escape(ref)}$", "$options": "i"}},
        {"id": ref},
    ):
        query["is_deleted"] = {"$ne": True}
        doc = await db.employees.find_one(query, {"_id": 0})
        if doc:
            return doc
    return None


# ===========================================================================
#  Automation endpoint — DEACTIVATE EMPLOYEE
# ===========================================================================
@api_router.post("/automation/employees/deactivate")
async def automation_deactivate_employee(request: Request):
    try:
        return await _automation_deactivate(request)
    except HTTPException as exc:
        return _as_response(exc)


async def _automation_deactivate(request: Request):
    key_doc = await authenticate_key(request, OP_DEACTIVATE)
    try:
        payload = await request.json()
    except Exception:
        raise _err(422, "VALIDATION_ERROR", "Request body must be valid JSON")
    if not isinstance(payload, dict):
        raise _err(422, "VALIDATION_ERROR", "Request body must be a JSON object")

    request_id = str(payload.get("request_id") or "").strip()
    if not request_id:
        await _record_usage(key_doc, requested_operation=OP_DEACTIVATE, result="failed",
                            http_status=422, failure_reason="request_id missing")
        raise _err(422, "VALIDATION_ERROR", "Required fields are missing or invalid",
                   {"operation": OP_DEACTIVATE,
                    "errors": {"request_id": "request_id is required"}})

    claim, replay = await _claim_request(key_doc, OP_DEACTIVATE, request_id, payload)
    if replay is not None:
        await _record_usage(key_doc, requested_operation=OP_DEACTIVATE, result="replayed",
                            http_status=200, request_id=request_id,
                            target_employee_id=str(replay.get("employee_id", "")))
        return replay
    try:
        result = await _do_deactivate(key_doc, payload, request_id)
    except HTTPException:
        await _finish_request(key_doc, request_id, "failed", None)
        raise
    await _finish_request(key_doc, request_id, "completed", result)
    return result


async def _do_deactivate(key_doc: dict, payload: dict, request_id: str) -> dict:
    emp_ref = str(payload.get("employee_id") or "").strip()
    action = str(payload.get("action") or "").strip().lower()
    inactive_type = str(payload.get("inactive_type") or "").strip()
    relieving_date = str(payload.get("relieving_date")
                         or payload.get("inactive_date") or "").strip()
    reason = str(payload.get("reason") or "").strip()

    errors = {}
    if not emp_ref:
        errors["employee_id"] = "Employee ID is required"
    if action != "deactivate":
        errors["action"] = "action must be exactly 'deactivate'"
    if not inactive_type:
        errors["inactive_type"] = "Inactive type is required (Relieved or Terminated)"
    elif inactive_type.lower() not in ("relieved", "terminated"):
        errors["inactive_type"] = "Inactive type must be 'Relieved' or 'Terminated'"
    else:
        inactive_type = inactive_type.capitalize()
    if not relieving_date:
        errors["relieving_date"] = "Relieving date is required"
    elif not _DATE_RE.match(relieving_date):
        errors["relieving_date"] = "Relieving date must use the YYYY-MM-DD format"

    if errors:
        await _record_usage(key_doc, requested_operation=OP_DEACTIVATE, result="failed",
                            http_status=422, request_id=request_id, target_employee_id=emp_ref,
                            failure_reason="; ".join(f"{k}: {v}" for k, v in errors.items()))
        await _notify_admin_failure(
            event="Employee Deactivation Automation Failed", operation=OP_DEACTIVATE,
            reason="; ".join(errors.values()), request_id=request_id, employee_label=emp_ref)
        raise _err(422, "VALIDATION_ERROR", "Required fields are missing or invalid",
                   {"operation": OP_DEACTIVATE, "request_id": request_id, "errors": errors})

    emp = await _find_employee(emp_ref)
    if not emp:
        await _record_usage(key_doc, requested_operation=OP_DEACTIVATE, result="failed",
                            http_status=404, request_id=request_id, target_employee_id=emp_ref,
                            failure_reason="Employee not found")
        await _notify_admin_failure(
            event="Employee Deactivation Automation Failed", operation=OP_DEACTIVATE,
            reason=f"Employee ID {emp_ref} was not found in HRMS.",
            request_id=request_id, employee_label=emp_ref)
        raise _err(404, "EMPLOYEE_NOT_FOUND", f"Employee '{emp_ref}' was not found",
                   {"operation": OP_DEACTIVATE, "request_id": request_id})

    label = f"{emp.get('custom_employee_id', '')} — {emp.get('full_name', '')}".strip(" —")
    if emp.get("employee_status") == EmployeeStatus.INACTIVE:
        await _record_usage(key_doc, requested_operation=OP_DEACTIVATE, result="already_inactive",
                            http_status=200, request_id=request_id, target_employee_id=emp_ref)
        return {
            "success": True,
            "operation": OP_DEACTIVATE,
            "request_id": request_id,
            "employee_id": emp.get("custom_employee_id") or emp_ref,
            "status": "Inactive",
            "inactive_type": emp.get("inactive_type"),
            "already_inactive": True,
            "message": "Employee is already inactive — no changes were made",
        }

    actor = _api_actor(key_doc)
    body = {"inactive_type": inactive_type, "inactive_date": relieving_date,
            "reason": reason or f"Deactivated via API automation ({request_id})",
            "last_day_payable": bool(payload.get("last_day_payable", False))}
    try:
        await hrms_deactivate_employee(emp["id"], _BodyShim(body), current_user=actor)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail)
        await _record_usage(key_doc, requested_operation=OP_DEACTIVATE, result="failed",
                            http_status=exc.status_code, request_id=request_id,
                            target_employee_id=emp_ref, failure_reason=str(detail)[:300])
        await _notify_admin_failure(
            event="Employee Deactivation Automation Failed", operation=OP_DEACTIVATE,
            reason=str(detail)[:300], request_id=request_id, employee_label=label)
        raise _err(exc.status_code, "OPERATION_FAILED", str(detail),
                   {"operation": OP_DEACTIVATE, "request_id": request_id})

    await _record_usage(key_doc, requested_operation=OP_DEACTIVATE, result="success",
                        http_status=200, request_id=request_id, target_employee_id=emp_ref)
    return {
        "success": True,
        "operation": OP_DEACTIVATE,
        "request_id": request_id,
        "employee_id": emp.get("custom_employee_id") or emp_ref,
        "status": "Inactive",
        "inactive_type": inactive_type,
        "relieving_date": relieving_date,
        "message": "Employee deactivated successfully",
    }
