"""BRSF Star Reward V2 Excel API layer — export batch, preview and confirm.

Shares the generic plumbing with the V1 flow in `brsf_excel.py`; the reward
month selected in the module decides which of the two runs.
"""
from __future__ import annotations

import asyncio
import copy
from calendar import monthrange

from fastapi import HTTPException

import brsf_excel_v2 as xl2
import brsf_v2 as v2
from brsf_stars import (
    _month_bounds,
    _save_line,
    _week_buckets,
    eligible_employees,
    month_lock,
)
from brsf_v2_api import _emergency_equivalent, _lines_for, compute_v2
from brsf_validation import validate_child_override, validate_monthly_entry, validate_override
from server import db, get_ist_now


def _parse_iso(value):
    from datetime import date
    if not value or len(str(value)) < 10:
        return None
    y, m, d = str(value)[:10].split("-")
    return date(int(y), int(m), int(d))


async def v2_rows(month: str, search: str = "", team: str = "") -> dict:
    """Effective V2 data for every eligible employee of the reward month.

    Read-only: `compute_v2` never writes a star record, so downloading a
    workbook can never create or change business data.
    """
    emps = await eligible_employees(month)
    contributions: dict = {}
    computed = []
    m_start, m_end = _month_bounds(month)
    days_in_month = monthrange(m_start.year, m_start.month)[1]

    async def _one(e):
        lines = await _lines_for(e, month)
        return e, await compute_v2(e, month, lines_override=copy.deepcopy(lines)), lines

    pairs = []
    for i in range(0, len(emps), 10):
        pairs.extend(await asyncio.gather(*[_one(e) for e in emps[i:i + 10]]))
    for e, result, lines in pairs:
        join = _parse_iso(e.get("date_of_joining"))
        exit_date = _parse_iso(e.get("inactive_date"))
        first_day = max(m_start, join) if join and join > m_start else m_start
        last_day = min(m_end, exit_date) if exit_date and exit_date < m_end else m_end
        computed.append({
            "employee": e, "result": result, "lines": lines,
            "values": xl2.exported_values(result, lines),
            "emergency_equivalent": _emergency_equivalent(lines),
            "weekly_original": _weekly_original(lines, result),
            "eligible_days": (last_day - first_day).days + 1,
            "days_in_month": days_in_month,
        })
        contributions.setdefault(e.get("team") or "", []).append(
            int((result.get("recognition") or {}).get("team_contribution") or 0))
    averages = {t: v2.team_average(vals) for t, vals in contributions.items()}
    for r in computed:
        emp_team = r["employee"].get("team") or ""
        r["team_average"] = averages.get(emp_team)
        r["team_total"] = sum(contributions.get(emp_team) or [])
        r["team_count"] = len(contributions.get(emp_team) or [])

    rows = computed
    needle = (search or "").strip().lower()
    if needle:
        rows = [r for r in rows if needle in (r["employee"].get("full_name") or "").lower()
                or needle in (r["employee"].get("custom_employee_id") or "").lower()]
    if team and team != "All":
        rows = [r for r in rows if (r["employee"].get("team") or "") == team]
    W = max([int(r["values"]["_W"]) for r in rows], default=0)
    return {"rows": rows, "W": W, "filtered": bool(needle or (team and team != "All"))}


def week_labels(month: str, rows: list) -> tuple:
    """Effective week labels (the combined week names both original ranges)."""
    res = next((r["result"] for r in rows if r["result"].get("weeks")), None)
    source_weeks = len(_week_buckets(*_month_bounds(month)))
    if not res:
        return [], source_weeks
    labels = []
    for w in res["weeks"]:
        if w.get("combined") and w.get("combined_from"):
            parts = " + ".join(f"{xl2.fmt_date(p['start'])} to {xl2.fmt_date(p['end'])}"
                               for p in w["combined_from"])
            labels.append(f"Combined: {parts}")
        else:
            labels.append(f"{xl2.fmt_date(w['start'])} to {xl2.fmt_date(w['end'])}")
    return labels, source_weeks


async def create_export_batch(month: str, W: int, rows: list, user: dict,
                              labels: list, source_weeks: int, filtered: bool) -> dict:
    lock = await month_lock(month)
    batch = {
        "id": xl2.new_id(), "month": month, "version": "V2", "schema": xl2.TEMPLATE_SCHEMA,
        "effective_weeks": W, "source_weeks": source_weeks, "week_labels": labels,
        "filtered": filtered, "finalized": bool(lock),
        "created_by": user.get("id"),
        "created_by_name": user.get("full_name") or user.get("username"),
        "created_at": xl2.utc_now_iso(),
        "rows": [{"row": xl2.FIRST_DATA_ROW + i, "employee_id": r["employee"]["id"],
                  "values": {k: v for k, v in r["values"].items() if not k.startswith("_")}}
                 for i, r in enumerate(rows)],
    }
    await db.brsf_export_batches.insert_one(dict(batch))
    batch.pop("_id", None)
    return batch


def _weekly_original(lines: dict, result: dict) -> dict:
    """Actual original weekly values per weekly criterion (never an allocation)."""
    out = {}
    for code in xl2.AGGREGATE_CODES:
        line = lines.get(code) or {}
        weekly = line.get("weekly") or []
        if weekly:
            out[code] = [int(w.get("value") or 0) for w in weekly]
            continue
        children = line.get("system_children") or []
        if children and all("week" in c for c in children):
            out[code] = [int(c.get("final", c.get("value")) or 0) for c in children]
    return out


def _distribution_for(code: str, value: int, W: int) -> list:
    return xl2.distribute(value, W)


def apply_change_to_line(line: dict, change: dict, user_label: str, batch_id=None) -> dict:
    """Write one previewed change onto a star line through the existing layers."""
    if change["target"] == "override":
        line["override_value"] = validate_override(line, change["imported"])
        line["override_reason"] = f"Excel Import (V2) — {change.get('filename') or 'workbook'}"
    elif change["target"] == "manual":
        line["manual_value"] = validate_monthly_entry(line, change["imported"])
        line["entry_mode"] = "monthly"
    elif change["code"] in xl2.RAW_AGGREGATE_CODES:
        line["manual_value"] = validate_monthly_entry(line, change["imported"])
        line["entry_mode"] = "monthly"
        line["excel_raw_stars"] = int(change["imported"])
        line["excel_distribution"] = change["distribution"]
        line["excel_batch_id"] = batch_id
    else:                                       # P05 weekly allocation
        co = dict(line.get("child_overrides") or {})
        for child, value in zip(line.get("system_children") or [], change["distribution"]):
            validate_child_override(line, value)
            co[child["key"]] = {"value": int(value),
                                "note": f"Excel monthly allocation ({change['imported']:+d})",
                                "by": user_label, "at": xl2.utc_now_iso()}
        line["child_overrides"] = co
        line["excel_raw_stars"] = int(change["imported"])
        line["excel_distribution"] = change["distribution"]
        line["excel_batch_id"] = batch_id
    return line


def _proposed_lines(lines: dict, changes: list) -> dict:
    """In-memory copy of the employee's lines with the proposed values applied."""
    proposed = copy.deepcopy(lines)
    for ch in changes:
        line = proposed.get(ch["code"])
        if not line:
            continue
        value = int(ch["imported"])
        if ch["code"] in xl2.CHILD_AGGREGATE_CODES:
            co = dict(line.get("child_overrides") or {})
            for child, weekly in zip(line.get("system_children") or [], ch["distribution"]):
                co[child["key"]] = {"value": int(weekly)}
            line["child_overrides"] = co
            line["excel_raw_stars"] = value
        elif ch["code"] in xl2.RAW_AGGREGATE_CODES:
            line["excel_raw_stars"] = value
            line["manual_value"] = value
            line["entry_mode"] = "monthly"
            line["final_value"] = float(value)
        elif ch["code"].startswith("N"):
            line["override_value"] = float(value)
            line["final_value"] = float(value)
        else:
            line["override_value"] = float(value)
            line["manual_value"] = float(value)
            line["final_value"] = float(value)
    return proposed


async def monetary_impact(month: str, current: dict, changes: list) -> dict:
    """Current vs proposed stars, recognition and reward for every changed employee.

    Both sides come from the authoritative V2 engine; the proposed side runs on an
    in-memory copy of the lines, so nothing is written.
    """
    by_emp: dict = {}
    for ch in changes:
        by_emp.setdefault(ch["employee_id"], []).append(ch)
    rows, cur_total, prop_total, excluded = [], 0.0, 0.0, 0
    increases = decreases = 0
    for eid, emp_changes in by_emp.items():
        cur = current.get(eid)
        if not cur:
            continue
        before = cur["result"]
        after = await compute_v2(cur["employee"], month, use_snapshot=False,
                                 lines_override=_proposed_lines(cur["lines"], emp_changes))
        b_money, a_money = before.get("money") or {}, after.get("money") or {}
        pending = (a_money.get("configuration_status") or "") != "Configured"
        b_reward = float(b_money.get("reward_amount") or 0)
        a_reward = float(a_money.get("reward_amount") or 0)
        if pending:
            excluded += 1
        else:
            cur_total += b_reward
            prop_total += a_reward
            if a_reward > b_reward:
                increases += 1
            elif a_reward < b_reward:
                decreases += 1
        rows.append({
            "employee_id": eid,
            "employee_code": cur["employee"].get("custom_employee_id"),
            "employee": cur["employee"].get("full_name"),
            "team": cur["employee"].get("team"),
            "criteria": ", ".join(sorted({c["code"] for c in emp_changes})),
            "current_stars": before.get("score"), "proposed_stars": after.get("score"),
            "current_rating": before.get("rating"), "proposed_rating": after.get("rating"),
            "reward_level": after.get("level"),
            "verified_extra_days": after.get("extra_days"),
            "payout_rate": f"{v2.rating_for(int(after.get('score') or 0), int(after.get('extra_days') or 0))['k']}/11",
            "applicable_salary": a_money.get("eligible_gross"),
            "cap": a_money.get("cap"),
            "current_reward": None if pending else b_reward,
            "proposed_reward": None if pending else a_reward,
            "difference": None if pending else round(a_reward - b_reward, 2),
            "learning_share": a_money.get("learning_share"),
            "attendance_share": a_money.get("attendance_share"),
            "current_recognition": (before.get("recognition") or {}).get("individual_recognition"),
            "proposed_recognition": (after.get("recognition") or {}).get("individual_recognition"),
            "status": a_money.get("configuration_status") or "Configured",
            "warnings": (after.get("review_flags") or [])[:3],
        })
    rows.sort(key=lambda r: (r["employee"] or ""))
    return {
        "rows": rows,
        "totals": {
            "employees": len(rows), "increases": increases, "decreases": decreases,
            "current_reward_total": round(cur_total, 2),
            "proposed_reward_total": round(prop_total, 2),
            "net_difference": round(prop_total - cur_total, 2),
            "excluded_employees": excluded,
        },
    }


async def build_preview(month: str, content: bytes, filename: str, user: dict) -> dict:
    """Validate an uploaded V2 workbook against the trusted export baseline."""
    parsed = xl2.read_workbook(content)
    info = parsed["info"]

    file_month = str(info.get("BRSF Month") or "")[:7]
    if file_month != month:
        raise HTTPException(
            status_code=400,
            detail=f"This workbook was exported for {xl2.month_label(file_month) if file_month else 'another month'}. "
                   f"The selected reward month is {xl2.month_label(month)} — download and upload the "
                   f"matching workbook.")
    if str(info.get("Policy Version") or "") != v2.version_for_month(month):
        raise HTTPException(
            status_code=400,
            detail=f"The selected reward month is {xl2.month_label(month)} and requires Star Reward "
                   f"Policy {v2.version_for_month(month)}. Please download and upload the "
                   f"corresponding {v2.version_for_month(month)} workbook.")
    if str(info.get("Template Schema Version") or "") != xl2.TEMPLATE_SCHEMA:
        raise HTTPException(
            status_code=400,
            detail="This workbook uses an earlier Star Reward template. Export a fresh workbook "
                   "for the selected month and reapply your changes.")

    batch = await db.brsf_export_batches.find_one({"id": info.get("Export Batch ID")}, {"_id": 0})
    if not batch or batch["month"] != month:
        raise HTTPException(status_code=400,
                            detail="This workbook does not match any export from this module for the "
                                   "selected month. Download a fresh workbook before importing.")

    data = await v2_rows(month)
    W = data["W"]
    if int(info.get("Effective Week Count") or 0) != W or int(batch["effective_weeks"]) != W:
        raise HTTPException(
            status_code=400,
            detail=f"{xl2.month_label(month)} has {W} effective calculation week(s); this workbook was "
                   f"built for {info.get('Effective Week Count')}. Download a fresh workbook.")
    if await month_lock(month):
        raise HTTPException(status_code=400,
                            detail=f"{xl2.month_label(month)} is finalized — imported changes are not "
                                   f"permitted for a finalized month.")

    current = {r["employee"]["id"]: r for r in data["rows"]}
    baseline = {b["employee_id"]: b for b in batch["rows"]}
    baseline_row = {b["row"]: b["employee_id"] for b in batch["rows"]}

    changes, errors, conflicts, review = [], [], [], []
    unchanged_cells, modified_employees = 0, set()
    for row, payload in sorted(parsed["rows"].items()):
        meta_emp = (parsed["employee_rows"].get(row) or {}).get("employee_id")
        expected = baseline_row.get(row)
        if not meta_emp or meta_emp not in baseline:
            errors.append({"row": row, "employee": payload["name"] or "(blank)", "code": "-",
                           "criteria": "Employee mapping", "status": "Invalid",
                           "message": "This row has no valid employee identity from the export — "
                                      "re-download the workbook."})
            continue
        if expected and expected != meta_emp:
            errors.append({"row": row, "employee": payload["name"] or "(blank)", "code": "-",
                           "criteria": "Employee mapping", "status": "Invalid",
                           "message": "Employee rows were moved or altered — re-download the workbook."})
            continue
        cur = current.get(meta_emp)
        if not cur:
            errors.append({"row": row, "employee": payload["name"] or "(blank)", "code": "-",
                           "criteria": "Employee eligibility", "status": "Invalid",
                           "message": "No longer an eligible employee for this reward month."})
            continue
        emp_name = cur["employee"].get("full_name")
        base_values = baseline[meta_emp]["values"]
        for code in payload.get("formula_codes") or []:
            errors.append({"row": row, "employee": emp_name, "code": code, "criteria": code,
                           "existing": cur["values"].get(code), "imported": "formula",
                           "status": "Invalid",
                           "message": "A formula was placed in a star input cell — enter a whole "
                                      "number instead."})
        for col, code, _h, _kind, _rule in xl2.V2_COLUMNS:
            if code in (payload.get("formula_codes") or []):
                continue
            raw = payload["values"].get(code)
            try:
                value = xl2.parse_value(code, raw)
            except HTTPException as exc:
                errors.append({"row": row, "employee": emp_name, "code": code,
                               "criteria": code, "existing": cur["values"].get(code),
                               "imported": raw, "status": "Invalid", "message": exc.detail})
                continue
            if value is None:
                continue                                   # blank = keep the current value
            exported = int(base_values.get(code, 0))
            live = int(cur["values"].get(code, 0))
            if value == live:
                unchanged_cells += 1
                continue                                   # already the effective HRMS value
            if value == exported:
                unchanged_cells += 1
                continue                                   # unchanged cell never overwrites HRMS
            if live != exported:
                conflicts.append({"row": row, "employee": emp_name, "code": code, "criteria": code,
                                  "exported": exported, "existing": live, "imported": value,
                                  "status": "Conflict",
                                  "message": "This criterion changed in HRMS after the export — "
                                             "re-download the workbook and re-enter the change."})
                continue
            try:
                xl2.check_limits(code, value, W)
            except HTTPException as exc:
                errors.append({"row": row, "employee": emp_name, "code": code, "criteria": code,
                               "existing": live, "imported": value, "status": "Invalid",
                               "message": exc.detail})
                continue
            line = (cur["lines"] or {}).get(code)
            if not line:
                errors.append({"row": row, "employee": emp_name, "code": code, "criteria": code,
                               "existing": live, "imported": value, "status": "Invalid",
                               "message": "No star record for this criterion yet — run Auto Calculate first."})
                continue
            change = {"row": row, "employee_id": meta_emp, "employee": emp_name, "code": code,
                      "criteria": line.get("name") or code, "line_id": line.get("id"),
                      "exported": exported, "existing": live, "imported": value,
                      "system_value": line.get("system_value"), "status": "Modified"}
            if code in xl2.AGGREGATE_CODES:
                change["distribution"] = _distribution_for(code, value, W)
                change["target"] = "aggregate"
                if code in xl2.CHILD_AGGREGATE_CODES:
                    children = line.get("system_children") or []
                    if len(children) != W:
                        errors.append({**change, "status": "Invalid",
                                       "message": f"{code} has {len(children)} weekly record(s) but the "
                                                  f"month has {W} effective week(s) — re-run Auto Calculate."})
                        continue
                    applicable = [c for c in children if c.get("applicable") is not False]
                    needed = sum(1 for d in change["distribution"] if d)
                    if needed > len(applicable):
                        errors.append({**change, "status": "Invalid",
                                       "message": f"{code} allocation needs {needed} week(s) with a verified "
                                                  f"finding, but only {len(applicable)} week(s) qualify — "
                                                  f"an Excel entry can never create evidence."})
                        continue
                elif code in xl2.OVERRIDE_AGGREGATE_CODES:
                    verified = sum(
                        1 for c in (line.get("system_children") or [])
                        if c.get("eligible_days") and c.get("avg_minutes") is not None
                        and c["avg_minutes"] < v2.RESEARCH_SHORTFALL_MINUTES)
                    if abs(value) > verified:
                        errors.append({**change, "status": "Invalid",
                                       "message": f"{code} can deduct at most {verified} star(s) this month — "
                                                  f"only {verified} week(s) carry a verified short-research "
                                                  f"finding and an Excel entry never creates evidence."})
                        continue
                    change["target"] = "override"
                    manual = [c for c in children
                              if (line.get("child_overrides") or {}).get(c.get("key"))]
                    if manual:
                        change["status"] = "Modified — review"
                        review.append({**change,
                                       "message": f"{len(manual)} existing manual weekly decision(s) will be "
                                                  f"replaced by the new monthly allocation."})
            elif code in xl2.MANUAL_MONTHLY_CODES:
                change["target"] = "manual"
            else:
                change["target"] = "override"
            if not line.get("id"):
                errors.append({**change, "status": "Invalid",
                               "message": "This month has no saved star records yet — run Auto Calculate first."})
                continue
            changes.append(change)
            modified_employees.add(meta_emp)

    money = await monetary_impact(month, current, changes)
    batch_doc = {
        "id": xl2.new_id(), "month": month, "version": "V2", "source": "Excel Import (V2)",
        "filename": filename, "export_batch_id": batch["id"], "effective_weeks": W,
        "changes": changes, "conflicts": conflicts, "errors": errors, "review": review,
        "created_by": user.get("id"),
        "created_by_name": user.get("full_name") or user.get("username"),
        "created_at": xl2.utc_now_iso(), "applied": False,
    }
    await db.brsf_import_batches.insert_one(dict(batch_doc))
    return {
        "batch_id": batch_doc["id"], "month": month, "version": "V2",
        "policy_version": "V2", "filename": filename, "effective_weeks": W,
        "source": batch_doc["source"],
        "summary": {
            "employees_in_file": len(parsed["rows"]),
            "valid_employees": len(current),
            "unchanged_employees": max(len(parsed["rows"]) - len(modified_employees), 0),
            "modified_employees": len(modified_employees),
            "changed_values": len(changes),
            "no_change": unchanged_cells,
            "errors": len(errors), "conflicts": len(conflicts),
            "review": len(review), "skipped": 0,
            "pending_salary": money["totals"]["excluded_employees"],
        },
        "changes": changes, "errors": errors + conflicts, "conflicts": conflicts,
        "review": review, "skipped": [],
        "monetary": money["rows"], "monetary_totals": money["totals"],
        "blocked": bool(errors or conflicts),
    }


async def apply_batch(batch: dict, user: dict) -> dict:
    """Apply a previewed V2 batch through the existing manual/override layers."""
    if batch.get("errors") or batch.get("conflicts"):
        raise HTTPException(status_code=400,
                            detail="This import contains invalid or conflicting values — correct the "
                                   "workbook and upload it again.")
    month = batch["month"]
    if await month_lock(month):
        raise HTTPException(status_code=400,
                            detail=f"{xl2.month_label(month)} was finalized after this preview — "
                                   f"the import was not applied.")
    data = await v2_rows(month)
    if data["W"] != batch["effective_weeks"]:
        raise HTTPException(status_code=400,
                            detail="The effective week configuration changed after this preview — "
                                   "download a fresh workbook.")
    current = {r["employee"]["id"]: r for r in data["rows"]}

    applied, failed = 0, []
    for ch in batch["changes"]:
        cur = current.get(ch["employee_id"])
        if not cur or int(cur["values"].get(ch["code"], 0)) != int(ch["existing"]):
            failed.append({**ch, "message": "The HRMS value changed after the preview — not applied."})
            continue
        line = await db.brsf_star_lines.find_one({"id": ch["line_id"]}, {"_id": 0})
        if not line:
            failed.append({**ch, "message": "Star line no longer exists"})
            continue
        prev_final = line.get("final_value")
        try:
            apply_change_to_line(line, {**ch, "filename": batch.get("filename")},
                                 user.get("full_name") or user.get("username"), batch["id"])
        except HTTPException as exc:
            failed.append({**ch, "message": exc.detail})
            continue
        line["changed_by"] = user.get("full_name") or user.get("username")
        line["changed_at"] = xl2.utc_now_iso()
        saved = await _save_line(line)
        await db.brsf_star_audit.insert_one({
            "id": xl2.new_id(), "employee_id": line["employee_id"], "year": line["year"],
            "month": line["month"], "code": line["code"], "criteria": line["name"],
            "action": "Excel Import (V2)", "policy_version": "V2",
            "previous_value": prev_final, "new_value": saved["final_value"],
            "exported_value": ch.get("exported"), "imported_value": ch["imported"],
            "weekly_allocation": ch.get("distribution"),
            "system_calculated_value": line.get("system_value"),
            "effective_weeks": batch["effective_weeks"],
            "reason": f"Excel Import (V2) from {batch.get('filename') or 'workbook'}",
            "source": "Excel Import (V2)", "export_batch_id": batch.get("export_batch_id"),
            "import_batch_id": batch["id"], "filename": batch.get("filename"),
            "updated_by": user.get("id"),
            "updated_by_name": user.get("full_name") or user.get("username"),
            "updated_at": get_ist_now().isoformat(),
        })
        applied += 1
    return {"applied": applied, "failed": failed}
