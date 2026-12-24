"""BRSF V2 — Employee Gross Salary configuration (effective-dated) + Excel bulk update.

Salaries live only here. Nothing is synced to Employee Master, Payroll or Payslip,
and no payment or payroll posting is ever triggered.
"""
import io
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import Body, Depends, File as FastAPIFile, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from server import api_router, db, get_current_user, get_ist_now
from brsf_stars import _require_star_admin, eligible_employees, month_lock
from brsf_v2 import cap_for_gross, is_v2

MONTH_RX = r"^\d{4}-\d{2}$"
HEADERS = ["Employee ID", "Employee Name", "Department", "Team", "Confirmation Date",
           "Eligible Gross Salary (INR)", "Effective Month (YYYY-MM)", "20% Cap (INR)", "Status"]
EDITABLE = {"Eligible Gross Salary (INR)", "Effective Month (YYYY-MM)"}
PENDING = "Pending Salary Configuration"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _valid_month(value: str, label="Effective month") -> str:
    v = str(value or "").strip()[:7]
    import re
    if not re.match(MONTH_RX, v):
        raise HTTPException(status_code=400, detail=f"{label} must use the YYYY-MM format")
    if not 1 <= int(v[5:7]) <= 12:
        raise HTTPException(status_code=400, detail=f"{label} has an invalid month")
    return v


def _valid_gross(value, label="Eligible gross salary"):
    if value in (None, ""):
        raise HTTPException(status_code=400, detail=f"{label} is required")
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{label} must be a number")
    if amount < 0:
        raise HTTPException(status_code=400, detail=f"{label} cannot be negative")
    return round(amount, 2)


async def applicable_salary(employee_id: str, month: str) -> Optional[dict]:
    """Latest configuration effective ON OR BEFORE the reward month. A future
    salary is never applied backwards."""
    rows = await db.brsf_employee_salaries.find(
        {"employee_id": employee_id, "effective_month": {"$lte": month[:7]}}, {"_id": 0}
    ).sort("effective_month", -1).to_list(1)
    return rows[0] if rows else None


async def salary_map(employee_ids: list, month: str) -> dict:
    out = {}
    for eid in employee_ids:
        out[eid] = await applicable_salary(eid, month)
    return out


def _row_for(emp: dict, sal: Optional[dict]) -> dict:
    gross = sal.get("gross_salary") if sal else None
    return {
        "employee_id": emp["id"],
        "custom_employee_id": emp.get("custom_employee_id") or emp.get("emp_id"),
        "full_name": emp.get("full_name"),
        "department": emp.get("department") or "Research Unit",
        "team": emp.get("team"),
        "designation": emp.get("designation"),
        "employee_status": emp.get("employee_status"),
        "confirmation_date": emp.get("confirmation_date"),
        "eligible_gross": gross,
        "effective_month": sal.get("effective_month") if sal else None,
        "cap": cap_for_gross(gross) if gross is not None else None,
        "status": "Configured" if sal else PENDING,
        "salary_id": sal.get("id") if sal else None,
        "updated_at": sal.get("updated_at") if sal else None,
    }


async def _rows(month: str, search: str = "", team: str = "", status: str = "") -> list:
    emps = await eligible_employees(month)
    if team and team != "All":
        emps = [e for e in emps if (e.get("team") or "") == team]
    if status and status != "All":
        emps = [e for e in emps if (e.get("employee_status") or "Active") == status]
    if search:
        q = search.strip().lower()
        emps = [e for e in emps if q in (e.get("full_name") or "").lower()
                or q in str(e.get("custom_employee_id") or "").lower()
                or q in str(e.get("emp_id") or "").lower()]
    sals = await salary_map([e["id"] for e in emps], month)
    return [_row_for(e, sals.get(e["id"])) for e in emps]


def _sorted(rows: list, sort_by: str, sort_dir: str) -> list:
    key = sort_by or "full_name"
    reverse = (sort_dir or "asc").lower() == "desc"

    def sk(r):
        v = r.get(key)
        if isinstance(v, (int, float)):
            return (0, v, "")
        return (1, 0, str(v or "").lower())
    return sorted(rows, key=sk, reverse=reverse)


# --------------------------------------------------------------- routes
@api_router.get("/brsf/v2/salaries")
async def list_salaries(month: str, search: str = "", team: str = "", status: str = "",
                        page: int = 1, limit: int = 25, sort_by: str = "full_name",
                        sort_dir: str = "asc", current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    month = _valid_month(month, "Month")
    rows = _sorted(await _rows(month, search, team, status), sort_by, sort_dir)
    total = len(rows)
    page, limit = max(int(page), 1), max(min(int(limit), 200), 1)
    start = (page - 1) * limit
    configured = sum(1 for r in rows if r["status"] == "Configured")
    return {"month": month, "version": "V2" if is_v2(month) else "V1",
            "rows": rows[start:start + limit], "total": total, "page": page, "limit": limit,
            "pages": max((total + limit - 1) // limit, 1),
            "summary": {"eligible": total, "configured": configured,
                        "pending": total - configured},
            "finalized": bool(await month_lock(month)),
            "teams": sorted({r["team"] for r in rows if r.get("team")})}


@api_router.post("/brsf/v2/salaries")
async def upsert_salary(payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    employee_id = str(payload.get("employee_id") or "").strip()
    effective_month = _valid_month(payload.get("effective_month"))
    gross = _valid_gross(payload.get("gross_salary"))
    if not employee_id:
        raise HTTPException(status_code=400, detail="Employee is required")
    emp = await db.employees.find_one({"id": employee_id, "is_deleted": {"$ne": True}},
                                      {"_id": 0, "id": 1, "full_name": 1, "custom_employee_id": 1})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if not any(e["id"] == employee_id for e in await eligible_employees(effective_month)):
        raise HTTPException(status_code=400,
                            detail="Employee is not an eligible Research Unit star-reward "
                                   "employee for that effective month")
    if await month_lock(effective_month):
        raise HTTPException(status_code=400,
                            detail=f"{effective_month} is finalized — reopen the month to change salaries")
    by = current_user.get("full_name") or current_user.get("username")
    key = {"employee_id": employee_id, "effective_month": effective_month}
    existing = await db.brsf_employee_salaries.find_one(key, {"_id": 0})
    entry = {"action": "updated" if existing else "created", "gross_salary": gross,
             "previous_gross": (existing or {}).get("gross_salary"), "by": by,
             "at": get_ist_now().isoformat()}
    await db.brsf_employee_salaries.update_one(key, {
        "$set": {**key, "gross_salary": gross, "employee_name": emp.get("full_name"),
                 "updated_at": _now(), "updated_by": by},
        "$setOnInsert": {"id": str(uuid.uuid4()), "created_at": _now(), "created_by": by},
        "$push": {"history": entry},
    }, upsert=True)
    saved = await db.brsf_employee_salaries.find_one(key, {"_id": 0})
    return {"success": True, "salary": saved, "cap": cap_for_gross(gross)}


@api_router.get("/brsf/v2/salaries/{employee_id}/history")
async def salary_history(employee_id: str, current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    rows = await db.brsf_employee_salaries.find({"employee_id": employee_id}, {"_id": 0}) \
        .sort("effective_month", -1).to_list(200)
    for r in rows:
        r["cap"] = cap_for_gross(r.get("gross_salary") or 0)
    return {"employee_id": employee_id, "records": rows}


@api_router.get("/brsf/v2/salaries/export")
async def export_salaries(month: str, search: str = "", team: str = "", status: str = "",
                          current_user: dict = Depends(get_current_user)):
    """Every matching eligible employee across all pages (blank where unconfigured)."""
    _require_star_admin(current_user)
    month = _valid_month(month, "Month")
    rows = _sorted(await _rows(month, search, team, status), "full_name", "asc")
    wb = Workbook()
    ws = wb.active
    ws.title = "Gross Salary"
    ws.append([f"BluBridge HRMS — Star Reward V2 Employee Gross Salary ({month})"])
    ws.append(["Edit only the Eligible Gross Salary and Effective Month columns. "
               "The 20% cap is calculated by HRMS and is never imported."])
    ws.append([])
    ws.append(HEADERS)
    head = ws.max_row
    for r in rows:
        ws.append([r["custom_employee_id"], r["full_name"], r["department"], r["team"],
                   r["confirmation_date"], r["eligible_gross"],
                   r["effective_month"] or month, r["cap"], r["status"]])
    for c in range(1, len(HEADERS) + 1):
        cell = ws.cell(row=head, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="063C88")
        cell.alignment = Alignment(horizontal="center")
        ws.column_dimensions[get_column_letter(c)].width = max(len(HEADERS[c - 1]) + 4, 16)
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition":
                                      f'attachment; filename="star-reward-gross-salary-{month}.xlsx"',
                                      "Cache-Control": "no-store"})


def _cell_month(value, fallback: str) -> str:
    if value in (None, ""):
        return fallback
    if isinstance(value, datetime):
        return value.strftime("%Y-%m")
    return str(value).strip()[:7]


@api_router.post("/brsf/v2/salaries/import/preview")
async def import_preview(month: str, file: UploadFile = FastAPIFile(...),
                         current_user: dict = Depends(get_current_user)):
    """Read-only preview — nothing is saved until the Admin confirms."""
    _require_star_admin(current_user)
    month = _valid_month(month, "Month")
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="Upload the .xlsx file exported from this page")
    try:
        wb = load_workbook(io.BytesIO(await file.read()), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="The file could not be read as an Excel workbook")
    ws = wb.active
    header_row = next((r for r in range(1, min(ws.max_row, 20) + 1)
                       if str(ws.cell(row=r, column=1).value or "").strip() == "Employee ID"), None)
    if not header_row:
        raise HTTPException(status_code=400, detail="The 'Employee ID' header row is missing")
    cols = {str(ws.cell(row=header_row, column=c).value or "").strip(): c
            for c in range(1, ws.max_column + 1)}
    for required in ("Employee ID", "Eligible Gross Salary (INR)", "Effective Month (YYYY-MM)"):
        if required not in cols:
            raise HTTPException(status_code=400, detail=f"Column '{required}' is missing")

    emps = {str(e.get("custom_employee_id") or e.get("emp_id") or "").strip().lower(): e
            for e in await eligible_employees(month)}
    seen, rows, counts = {}, [], {"new": 0, "changed": 0, "unchanged": 0, "invalid": 0}
    for r in range(header_row + 1, ws.max_row + 1):
        raw_id = str(ws.cell(row=r, column=cols["Employee ID"]).value or "").strip()
        if not raw_id:
            continue
        gross_cell = ws.cell(row=r, column=cols["Eligible Gross Salary (INR)"]).value
        eff = _cell_month(ws.cell(row=r, column=cols["Effective Month (YYYY-MM)"]).value, month)
        emp = emps.get(raw_id.lower())
        errors = []
        if not emp:
            errors.append("Employee ID not found among eligible star-reward employees")
        if gross_cell in (None, ""):
            errors.append("Eligible gross salary is empty")
        else:
            try:
                gross = round(float(gross_cell), 2)
                if gross < 0:
                    errors.append("Eligible gross salary cannot be negative")
            except (TypeError, ValueError):
                errors.append("Eligible gross salary must be a number")
                gross = None
        import re as _re
        if not _re.match(MONTH_RX, eff):
            errors.append("Effective month must use the YYYY-MM format")
        if emp and not errors and await month_lock(eff):
            errors.append(f"{eff} is finalized and locked")
        dup_key = f"{raw_id.lower()}|{eff}"
        if dup_key in seen and not errors:
            errors.append(f"Duplicate row for this employee and effective month (row {seen[dup_key]})")
        seen.setdefault(dup_key, r)

        current = await applicable_salary(emp["id"], eff) if emp and not errors else None
        old = None
        if current and current.get("effective_month") == eff:
            old = current.get("gross_salary")
        new_gross = None if errors else round(float(gross_cell), 2)
        if errors:
            state = "invalid"
        elif old is None:
            state = "new"
        elif abs(float(old) - float(new_gross)) < 0.005:
            state = "unchanged"
        else:
            state = "changed"
        counts[state] += 1
        rows.append({"row": r, "employee_code": raw_id,
                     "employee_id": emp["id"] if emp else None,
                     "full_name": emp.get("full_name") if emp else None,
                     "old_gross": old, "new_gross": new_gross, "effective_month": eff,
                     "cap": cap_for_gross(new_gross) if new_gross is not None else None,
                     "state": state, "errors": errors})
    batch = {
        "id": str(uuid.uuid4()), "month": month, "rows": rows, "counts": counts,
        "total_rows": len(rows),
        "total_new_gross": round(sum(r["new_gross"] or 0 for r in rows if r["state"] != "invalid"), 2),
        "created_by": current_user.get("full_name") or current_user.get("username"),
        "created_at": _now(), "created_dt": datetime.now(timezone.utc),
        "applied": False, "file_name": file.filename,
    }
    await db.brsf_salary_import_batches.insert_one(dict(batch))
    batch.pop("created_dt", None)
    return batch


@api_router.post("/brsf/v2/salaries/import/commit")
async def import_commit(payload: dict = Body(...), current_user: dict = Depends(get_current_user)):
    _require_star_admin(current_user)
    batch_id = str(payload.get("batch_id") or "")
    batch = await db.brsf_salary_import_batches.find_one({"id": batch_id}, {"_id": 0})
    if not batch:
        raise HTTPException(status_code=404, detail="Import preview not found — upload the file again")
    if batch.get("applied"):
        raise HTTPException(status_code=400, detail="This import has already been applied")
    by = current_user.get("full_name") or current_user.get("username")
    applied, skipped = 0, 0
    for row in batch["rows"]:
        if row["state"] in ("invalid", "unchanged") or not row.get("employee_id"):
            skipped += 1
            continue
        if await month_lock(row["effective_month"]):
            skipped += 1
            continue
        key = {"employee_id": row["employee_id"], "effective_month": row["effective_month"]}
        existing = await db.brsf_employee_salaries.find_one(key, {"_id": 0, "gross_salary": 1})
        await db.brsf_employee_salaries.update_one(key, {
            "$set": {**key, "gross_salary": row["new_gross"], "employee_name": row["full_name"],
                     "updated_at": _now(), "updated_by": by},
            "$setOnInsert": {"id": str(uuid.uuid4()), "created_at": _now(), "created_by": by},
            "$push": {"history": {"action": "excel_import", "gross_salary": row["new_gross"],
                                  "previous_gross": (existing or {}).get("gross_salary"),
                                  "batch_id": batch_id, "by": by,
                                  "at": get_ist_now().isoformat()}},
        }, upsert=True)
        applied += 1
    await db.brsf_salary_import_batches.update_one(
        {"id": batch_id}, {"$set": {"applied": True, "applied_by": by, "applied_at": _now(),
                                    "applied_rows": applied, "skipped_rows": skipped}})
    return {"success": True, "applied": applied, "skipped": skipped,
            "message": f"{applied} salary record(s) updated from Excel."}


async def ensure_salary_indexes():
    await db.brsf_employee_salaries.create_index(
        [("employee_id", 1), ("effective_month", 1)], unique=True, name="brsf_salary_unique")
    await db.brsf_employee_salaries.create_index("id", name="brsf_salary_id")
    await db.brsf_salary_import_batches.create_index(
        "created_dt", name="brsf_salary_batch_ttl", expireAfterSeconds=7 * 24 * 3600)
