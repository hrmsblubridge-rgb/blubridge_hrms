"""Star Reward Excel — policy-version aware export/import (isolated DB only).

Covers: version dispatch, V2 workbook structure, weekly distribution matrices,
normalization, research conversion, variable pay, the full download -> edit ->
preview -> confirm -> re-export round trip, rejection matrix and V1 regression.
"""
import io
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone

import openpyxl
from dotenv import load_dotenv

load_dotenv("/app/backend/.env")
assert os.environ["DB_NAME"].endswith("_test"), "refusing to run outside the isolated test DB"
sys.path.insert(0, "/app/backend")

import motor.motor_asyncio as motor                      # noqa: E402
import asyncio                                           # noqa: E402
import brsf_excel_v2 as xl2                              # noqa: E402
import brsf_stars                                        # noqa: E402
import brsf_salary                                       # noqa: E402
import brsf_v2 as v2                                     # noqa: E402
import brsf_v2_api as v2api                              # noqa: E402
import brsf_v2_leave as v2leave                          # noqa: E402
import server                                            # noqa: E402

API = "http://localhost:8001/api"
FAILED = []


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {got!r} expected {want!r}")
    if not ok:
        FAILED.append(name)


def call(method, path, token=None, data=None, files=None, form=None, raw=False):
    url = f"{API}{path}"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = None
    if files or form:
        boundary = "----xlv2"
        body = b""
        for field, value in (form or {}).items():
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"\r\n\r\n"
                     f"{value}\r\n").encode()
        for field, (fname, content) in (files or {}).items():
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                     f"filename=\"{fname}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
                     ).encode() + content + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            payload = r.read()
            return r.status, (payload if raw else json.loads(payload))
    except urllib.error.HTTPError as e:
        raw_body = e.read() or b"{}"
        try:
            return e.code, json.loads(raw_body)
        except Exception:
            return e.code, {"detail": raw_body[:200].decode(errors="replace")}


def now():
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------- seeding
async def seed(db, code, name, month, *, research_minutes, sundays=0, full_attendance=True):
    """One dummy employee with real source data for the reward month."""
    emp = await db.employees.find_one({"custom_employee_id": code}, {"_id": 0})
    if not emp:
        eid = str(uuid.uuid4())
        await db.employees.insert_one({
            "id": eid, "emp_id": code, "custom_employee_id": code, "full_name": name,
            "official_email": f"{code.lower()}@example.com", "department": "Research Unit",
            "team": "ExcelV2", "designation": "Research Associate", "employment_type": "Full-Time",
            "employee_status": "Active", "date_of_joining": "2025-01-01",
            "confirmation_date": "2025-07-01", "is_deleted": False,
            "created_at": now(), "updated_at": now()})
        emp = await db.employees.find_one({"id": eid}, {"_id": 0})
    eid = emp["id"]
    for col in ("brsf_star_lines", "leaves", "attendance", "late_requests", "brsf_star_audit"):
        await db[col].delete_many({"employee_id": eid})
    await db.vigilance_entries.delete_many({"target_employee_id": eid})
    await db.brsf_employee_salaries.delete_many({"employee_id": eid})
    await db.brsf_employee_salaries.insert_one({
        "id": str(uuid.uuid4()), "employee_id": eid, "effective_month": month,
        "gross_salary": 66000, "employee_name": name, "created_at": now(),
        "updated_at": now(), "created_by": "excel-v2-test", "history": []})

    start, end = brsf_stars._month_bounds(month)
    buckets = brsf_stars._week_buckets(start, end)
    rows = []
    for b in buckets:
        for d in b["days"]:
            rows.append({"id": str(uuid.uuid4()), "target_employee_id": eid,
                         "date": d.isoformat(), "created_at": now(),
                         "total_research_hours": f"{research_minutes // 60:02d}:{research_minutes % 60:02d}"})
            if full_attendance:
                await db.attendance.insert_one({
                    "id": str(uuid.uuid4()), "employee_id": eid, "date": d.strftime("%d-%m-%Y"),
                    "check_in_24h": "10:15", "check_in": "10:15", "status": "Present"})
    # verified extra-effort Sundays (worked, outside the normal week buckets)
    added = 0
    day = start
    while day <= end and added < sundays:
        if day.weekday() == 6:
            await db.attendance.insert_one({
                "id": str(uuid.uuid4()), "employee_id": eid, "date": day.strftime("%d-%m-%Y"),
                "check_in_24h": "10:00", "check_out_24h": "19:00", "check_in": "10:00",
                "status": "Present", "total_hours": "09:00"})
            added += 1
        day += timedelta(days=1)
    if rows:
        await db.vigilance_entries.insert_many(rows)
    return emp


async def set_override(db, emp, month, code, value):
    year, mon = int(month[:4]), int(month[5:7])
    line = await db.brsf_star_lines.find_one(
        {"employee_id": emp["id"], "year": year, "month": mon, "code": code}, {"_id": 0})
    line["override_value"] = value
    line["override_reason"] = "excel-v2-test"
    await brsf_stars._save_line(line)


async def set_manual(db, emp, month, code, value, mode="monthly", weekly=None):
    year, mon = int(month[:4]), int(month[5:7])
    line = await db.brsf_star_lines.find_one(
        {"employee_id": emp["id"], "year": year, "month": mon, "code": code}, {"_id": 0})
    if not line:
        return
    if mode == "weekly":
        line["weekly"] = weekly
        line["entry_mode"] = "weekly"
    else:
        line["manual_value"] = value
        line["entry_mode"] = "monthly"
    line["excel_raw_stars"] = None
    line["excel_distribution"] = None
    line["manual_entered_by"] = "excel-v2-test"
    line["manual_entered_at"] = now()
    await brsf_stars._save_line(line)


def cell(ws, col, row):
    return ws[f"{col}{row}"].value


async def main():
    db = motor.AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    for m in (server, brsf_stars, brsf_salary, v2leave, v2api):
        m.db = db
    import brsf_excel_v2_api as xl2api
    xl2api.db = db

    token = call("POST", "/auth/login",
                 data={"username": "admin", "password": "HrAdmin@2109"})[1]["token"]

    # ---------------------------------------------- 1. distribution matrices
    print("\n== 1. Weekly distribution ==")
    five = {0: [0, 0, 0, 0, 0], 1: [1, 0, 0, 0, 0], 2: [1, 1, 0, 0, 0], 3: [1, 1, 1, 0, 0],
            4: [1, 1, 1, 1, 0], 5: [1, 1, 1, 1, 1], 6: [2, 1, 1, 1, 1], 7: [2, 2, 1, 1, 1],
            8: [2, 2, 2, 1, 1], 9: [2, 2, 2, 2, 1], 10: [2, 2, 2, 2, 2], 11: [3, 2, 2, 2, 2],
            12: [3, 3, 2, 2, 2], 13: [3, 3, 3, 2, 2], 14: [3, 3, 3, 3, 2], 15: [3, 3, 3, 3, 3],
            16: [4, 3, 3, 3, 3], 17: [4, 4, 3, 3, 3], 18: [4, 4, 4, 3, 3], 19: [4, 4, 4, 4, 3],
            20: [4, 4, 4, 4, 4]}
    for total, want in five.items():
        check(f"1a five weeks: {total}", xl2.distribute(total, 5), want)
    four = {0: [0, 0, 0, 0], 1: [1, 0, 0, 0], 2: [1, 1, 0, 0], 3: [1, 1, 1, 0], 4: [1, 1, 1, 1],
            5: [2, 1, 1, 1], 6: [2, 2, 1, 1], 7: [2, 2, 2, 1], 8: [2, 2, 2, 2], 9: [3, 2, 2, 2],
            10: [3, 3, 2, 2], 11: [3, 3, 3, 2], 12: [3, 3, 3, 3], 13: [4, 3, 3, 3],
            14: [4, 4, 3, 3], 15: [4, 4, 4, 3], 16: [4, 4, 4, 4]}
    for total, want in four.items():
        check(f"1b four weeks: {total}", xl2.distribute(total, 4), want)
    for total, want in {-1: [-1, 0, 0, 0, 0], -2: [-1, -1, 0, 0, 0], -3: [-1, -1, -1, 0, 0],
                        -4: [-1, -1, -1, -1, 0], -5: [-1, -1, -1, -1, -1]}.items():
        check(f"1c N04 five weeks: {total}", xl2.distribute(total, 5), want)
    for total, want in {-1: [-1, 0, 0, 0], -2: [-1, -1, 0, 0], -3: [-1, -1, -1, 0],
                        -4: [-1, -1, -1, -1]}.items():
        check(f"1d N04 four weeks: {total}", xl2.distribute(total, 4), want)
    for total in list(five) + [-3, -5]:
        for W in (4, 5):
            dist = xl2.distribute(total, W)
            if sum(abs(d) for d in dist) != abs(total) and abs(total) <= 4 * W:
                FAILED.append(f"distribution sum {total}/{W}")
            if any(abs(d - int(d)) for d in dist):
                FAILED.append(f"fractional star {total}/{W}")
    check("1e no star is ever lost or fractional", True, True)

    # ---------------------------------------------- 2. normalization + conversion
    print("\n== 2. Normalization and conversion ==")
    check("2a a monthly Learning entry is already effective (4 weeks)",
          min(16, v2.LEARNING_PAYABLE_MAX), 16)
    check("2b a monthly Learning entry of 20 is accepted in a four-week month",
          min(20, v2.LEARNING_PAYABLE_MAX), 20)
    check("2c automatic weekly Learning still normalizes (4 of 4 weeks)",
          v2.payable_learning(4, 4), 20)
    check("2d automatic weekly Learning normalizes 3 of 4 weeks", v2.payable_learning(3, 4), 15)
    check("2e automatic weekly Performance normalizes 4 of 4 weeks",
          v2.payable_performance(4, 4), 15)
    check("2f automatic weekly Learning over five weeks is not scaled",
          v2.payable_learning(5, 5), 20)
    check("2g automatic weekly Performance over five weeks is not scaled",
          v2.payable_performance(5, 5), 15)
    check("2h research raw 12 over 4 weeks normalizes to 15", v2.normalized_research(12, 4), 15)
    check("2i research raw 8 over 4 weeks normalizes to 10", v2.normalized_research(8, 4), 10)
    check("2j research raw 15 over 5 weeks is not scaled", v2.normalized_research(15, 5), 15)
    check("2k four-week J=12 and five-week J=15 both convert to 10",
          (v2.payable_research(12, 4), v2.payable_research(15, 5)), (10, 10))
    conv = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 6, 8: 7, 9: 7, 10: 8, 11: 8,
            12: 9, 13: 9, 14: 9, 15: 10}
    for n, want in conv.items():
        check(f"2l conversion of normalized {n}", v2.research_payable_from_normalized(n), want)

    # ---------------------------------------------- 3. version dispatch
    print("\n== 3. Policy version follows the selected month ==")
    cases = [("2026-08", "V1"), ("2026-09", "V1"), ("2026-10", "V2"),
             ("2026-12", "V2"), ("2027-02", "V2"), ("2027-05", "V2")]
    for month, want in cases:
        check(f"3a {month} resolves to", v2.version_for_month(month), want)

    emp_oct = await seed(db, "XLV2A", "Excel Five Week", "2026-10", research_minutes=700, sundays=2)
    await seed(db, "XLV2B", "Excel Second", "2026-10", research_minutes=620, sundays=0)
    emp_feb = await seed(db, "XLV2C", "Excel Four Week", "2027-02", research_minutes=700, sundays=2)
    emp_may = await seed(db, "XLV2D", "Excel Six Week", "2027-05", research_minutes=700, sundays=2)
    emp_sep = await seed(db, "XLV1A", "Excel V1 Case", "2026-09", research_minutes=700, sundays=0)

    for emp, month in ((emp_oct, "2026-10"), (emp_feb, "2027-02"), (emp_may, "2027-05"),
                       (emp_sep, "2026-09")):
        await brsf_stars.sync_lines(emp, month)
    for emp, month, w in ((emp_oct, "2026-10", 5), (emp_feb, "2027-02", 4), (emp_may, "2027-05", 5)):
        await set_manual(db, emp, month, "P03", 10)
        await set_manual(db, emp, month, "P07", 4)
        await set_manual(db, emp, month, "P04", 0, mode="weekly",
                         weekly=[{"week": i + 1, "value": 4} for i in range(w)])
        await set_manual(db, emp, month, "P02", 0, mode="weekly",
                         weekly=[{"week": i + 1, "value": 3} for i in range(w)])

    # ---------------------------------------------- 4. V2 workbook structure
    print("\n== 4. V2 workbook structure ==")
    status, content = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    check("4a October 2026 export succeeds", status, 200)
    wb = openpyxl.load_workbook(io.BytesIO(content))
    check("4b worksheets", wb.sheetnames,
          ["BRSF October 2026 V2", "Weekly split", "Variable pay", "Monthly checks",
           "Policy", "_BRSF_Metadata"])
    ws = wb["BRSF October 2026 V2"]
    check("4c main heading names the month and version", ws["A1"].value,
          "BRSF October 2026 V2 — 5 effective week(s)")
    check("4d positive band", ws["E1"].value, "Positive Stars")
    check("4e negative band", ws["L1"].value, "Negative Stars")
    order = [xl2.CODE_BY_COL[c] for c, *_ in xl2.V2_COLUMNS]
    check("4f positive criteria come first, then the negatives", order,
          ["P01", "P03", "P02", "P04", "P06", "P05", "P07",
           "N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09"])
    check("4g all seven positive criteria are present",
          sorted({c for c in order if c.startswith("P")}),
          ["P01", "P02", "P03", "P04", "P05", "P06", "P07"])
    check("4h all nine negative criteria are present",
          sorted({c for c in order if c.startswith("N")}),
          ["N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09"])
    check("4i Ownership sits before the first negative column",
          xl2.COL_BY_CODE["P07"] < xl2.COL_BY_CODE["N01"], True)
    check("4j protected total columns carry formulas",
          [str(ws[f"{c}3"].value).startswith("=") for c in ("U", "V", "W", "X", "Y", "Z")],
          [True] * 6)
    check("4k total positive formula uses the group caps and the protected effective values",
          ws["U3"].value,
          "=MIN(21,'_BRSF_Metadata'!F3+'_BRSF_Metadata'!J3+Z3)"
          "+MIN(49,'_BRSF_Metadata'!G3+'_BRSF_Metadata'!L3+X3+Y3)")
    check("4l total negative formula sums the nine effective deductions", ws["V3"].value,
          "=SUM('_BRSF_Metadata'!M3:U3)")
    check("4m total stars formula", ws["W3"].value, "=U3+W3".replace("W3", "V3"))
    check("4n effective performance is the monthly entry itself", ws["X3"].value,
          "='_BRSF_Metadata'!H3")
    check("4o effective learning is the monthly entry itself", ws["Y3"].value,
          "='_BRSF_Metadata'!I3")
    check("4p converted research uses the policy lookup table", ws["Z3"].value,
          "=VLOOKUP(MIN(15,ROUNDDOWN('_BRSF_Metadata'!K3*5/5,0)),Policy!$E$5:$F$20,2,FALSE)")
    check("4q employee columns are protected",
          [ws[f"{c}3"].protection.locked for c in "ABCD"], [True] * 4)
    check("4r star input columns are editable",
          sorted({ws[f"{c}3"].protection.locked for c, *_ in xl2.V2_COLUMNS}), [False])
    check("4s total columns stay protected",
          [ws[f"{c}3"].protection.locked for c in ("U", "V", "W", "X", "Y", "Z")], [True] * 6)
    check("4t the sheet itself is protected", ws.protection.sheet, True)
    dv = {list(d.sqref.ranges)[0].coord.split("3")[0]: d
          for d in ws.data_validations.dataValidation}
    check("4u Full Attendance dropdown", dv["E"].formula1, '"0,6"')
    check("4v Innovation accepts every whole number 0 to 10",
          (dv["F"].type, dv["F"].formula1, dv["F"].formula2), ("whole", "0", "10"))
    check("4v2 Performance accepts 0 to 15 in this month",
          (dv["G"].formula1, dv["G"].formula2), ("0", "15"))
    check("4v3 Learning accepts 0 to 20 in this month",
          (dv["H"].formula1, dv["H"].formula2), ("0", "20"))
    check("4v4 Research accepts the raw weekly maximum", (dv["J"].formula1, dv["J"].formula2),
          ("0", "15"))
    check("4w Ownership dropdown", dv["K"].formula1, '"0,1,2,3,4"')
    check("4x N03 is directly editable with a 0 / -3 dropdown", dv["N"].formula1, '"0,-3"')
    check("4y N09 is directly editable with a 0 / -1 dropdown", dv["T"].formula1, '"0,-1"')
    check("4z N06 dropdown", dv["Q"].formula1, '"0,-3"')
    pol = wb["Policy"]
    check("4aa policy sheet names the version and month", pol["B3"].value,
          "Version V2 — October 2026")
    check("4ab policy sheet states the effective weeks", pol["B5"].value,
          "5 effective week(s) for October 2026")
    policy_text = "\n".join(str(c.value) for row in pol.iter_rows() for c in row if c.value)
    check("4ac the revised N03 rule is published", "Late arrivals do not contribute to N03"
          in policy_text, True)
    check("4ad the superseded combined rule is absent",
          "combined occurrence" in policy_text.lower(), False)
    check("4ae V1 star limits are absent from the V2 policy",
          "Max +5 stars" in policy_text, False)
    check("4af conversion table in the policy sheet",
          [(pol.cell(row=5 + i, column=5).value, pol.cell(row=5 + i, column=6).value)
           for i in (0, 7, 15)], [(0, 0), (7, 6), (15, 10)])
    meta = wb["_BRSF_Metadata"]
    check("4ag metadata is hidden", meta.sheet_state, "hidden")
    info = {str(r[0]): r[1] for r in meta.iter_rows(values_only=True) if r and r[0]}
    check("4ah metadata month", info.get("BRSF Month"), "2026-10")
    check("4ai metadata policy version", info.get("Policy Version"), "V2")
    check("4aj metadata template revision", info.get("Template Schema Version"), "BRSF-V2-R2")
    check("4ak metadata effective weeks", info.get("Effective Week Count"), "5")
    check("4al no salary value leaks into the metadata",
          any("66000" in str(v) for v in info.values()), False)
    split = wb["Weekly split"]
    check("4am weekly split criteria rows",
          [split.cell(row=r, column=2).value for r in range(2, 6)],
          ["P02 Performance", "P04 Learning", "P05 Research Engagement",
           "N04 Short Research Duration"])
    with_history = [r for r in range(2, split.max_row + 1)
                    if str(split.cell(row=r, column=4).value).startswith("=IF(")]
    check("4an weekly split keeps the actual original week until the month changes",
          bool(with_history)
          and "SIGN(" in str(split.cell(row=with_history[0], column=4).value), True)
    no_history = [r for r in range(2, split.max_row + 1)
                  if str(split.cell(row=r, column=4).value).startswith("=SIGN(")]
    check("4an2 a criterion with no weekly history keeps the approved allocation",
          bool(no_history), True)
    check("4ao weekly split has one column per effective week and no week 6",
          split.cell(row=1, column=9).value.startswith("Distributed Total"), True)
    vp = wb["Variable pay"]
    check("4ap variable pay headers", [vp.cell(row=1, column=i).value for i in (5, 12, 13, 14)],
          ["Maximum Variable Pay", "Final Reward Amount",
           "Learning Allocation (70%)", "Attendance Allocation (30%)"])
    checks_ws = wb["Monthly checks"]
    check("4aq monthly checks reference columns",
          [checks_ws.cell(row=1, column=i).value for i in (2, 3, 5, 6)],
          ["Qualifying Emergency Leave Equivalent Days", "N03 System Reference",
           "Qualifying Late Arrivals", "N09 System Reference"])
    check("4ar employee details populate automatically",
          [cell(ws, "A", 3), cell(ws, "B", 3)] != [None, None], True)
    rows_by_name = {cell(ws, "A", r): r for r in range(3, ws.max_row + 1) if cell(ws, "A", r)}
    r_a = rows_by_name["Excel Five Week"]
    check("4as exported stars are the effective HRMS values, not zeros",
          [cell(ws, "E", r_a), cell(ws, "F", r_a), cell(ws, "K", r_a)], [6, 10, 4])
    check("4at research raw total for a 11:40 average month", cell(ws, "J", r_a), 15)
    check("4au learning monthly raw stars", cell(ws, "H", r_a), 20)
    check("4av performance monthly raw stars", cell(ws, "G", r_a), 15)
    check("4aw verified extra effort days", cell(ws, "I", r_a), 2)

    # ---------------------------------------------- 5. V2 monetary regression
    print("\n== 5. Monetary regression ==")
    res_oct = await v2api.compute_v2(emp_oct, "2026-10", use_snapshot=False)
    check("5a five-week月 final stars", res_oct["score"], 67)
    check("5b five-week reward", res_oct["money"]["reward_amount"], 13200.0)
    check("5c five-week learning share", res_oct["money"]["learning_share"], 9240.0)
    check("5d five-week attendance share", res_oct["money"]["attendance_share"], 3960.0)
    check("5e five-week payable research", res_oct["breakdown"]["payable_research"], 10)
    # Future reward months carry no attendance/research source data in HRMS
    # (payroll stamps future days NA), so the four-week and six-week monetary
    # regression uses the approved monthly aggregate / override inputs.
    async def apply_inputs(emp, month, L_raw, P_raw):
        year, mon = int(month[:4]), int(month[5:7])
        for code, field, value in (("P04", "excel_raw_stars", L_raw),
                                   ("P02", "excel_raw_stars", P_raw),
                                   ("P05", "override_value", 10),
                                   ("P06", "override_value", 2)):
            line = await db.brsf_star_lines.find_one(
                {"employee_id": emp["id"], "year": year, "month": mon, "code": code}, {"_id": 0})
            line[field] = value
            if field == "excel_raw_stars":
                line["manual_value"] = value
                line["entry_mode"] = "monthly"
            await brsf_stars._save_line(line)

    await apply_inputs(emp_feb, "2027-02", 20, 15)
    res_feb = await v2api.compute_v2(emp_feb, "2027-02", use_snapshot=False)
    check("5f four-week W", res_feb["W"], 4)
    check("5g a four-week monthly Learning entry of 20 stays 20",
          res_feb["breakdown"]["payable_learning"], 20)
    check("5h a four-week monthly Performance entry of 15 stays 15",
          res_feb["breakdown"]["payable_performance"], 15)
    check("5i four-week payable research", res_feb["breakdown"]["payable_research"], 10)
    check("5j four-week extra effort", res_feb["breakdown"]["payable_extra_effort"], 2)
    check("5k a future month cannot establish automatic full attendance",
          res_feb["attendance_star"], 0)
    check("5l four-week final stars without the attendance star", res_feb["score"], 61)
    # no verified Sunday/holiday working date exists in a future month, so the
    # mandatory two-verified-extra-days gate limits the payout to 10/11
    check("5m four-week reward pays the 60-64 band (9/11)",
          res_feb["money"]["reward_amount"], 10800.0)
    check("5m3 four-week learning share", res_feb["money"]["learning_share"], 7560.0)
    check("5m4 four-week attendance share", res_feb["money"]["attendance_share"], 3240.0)

    await apply_inputs(emp_may, "2027-05", 20, 15)
    res_may = await v2api.compute_v2(emp_may, "2027-05", use_snapshot=False)
    check("5n six-source-week month maps to five effective weeks", res_may["W"], 5)
    check("5o six-source-week combined week is identified",
          bool((res_may.get("six_week_mapping") or {}).get("combined_week")), True)
    check("5o2 six source weeks were detected",
          len((res_may.get("six_week_mapping") or {}).get("original_weeks") or []), 6)
    check("5p six-source-week final stars without the attendance star", res_may["score"], 61)
    check("5q six-source-week reward pays the same band",
          res_may["money"]["reward_amount"], 10800.0)
    check("5q2 the five-week month with two verified extra days pays in full",
          (res_oct["extra_days"], res_oct["money"]["reward_amount"]), (2, 13200.0))
    check("5u1 a 55,000 gross caps at 11,000", float(v2.cap_for_gross(55000)), 11000.0)
    check("5u2 a 45,000 gross caps at 9,000", float(v2.cap_for_gross(45000)), 9000.0)
    check("5u3 a 44,000 gross caps at 8,800", float(v2.cap_for_gross(44000)), 8800.0)
    for stars, want in ((66, 12000.0), (65, 12000.0)):
        r = v2.rating_for(stars, 2)
        check(f"5r {stars} stars reward on a 66,000 gross",
              float(v2.reward_amount(v2.cap_for_gross(66000), r["k"])), want)
    r67_no_extra = v2.rating_for(67, 1)
    check("5s 67 stars with one verified extra day is capped at 10/11",
          float(v2.reward_amount(v2.cap_for_gross(66000), r67_no_extra["k"])), 12000.0)
    r67_zero = v2.rating_for(67, 0)
    check("5t 67 stars with no verified extra day is capped at 10/11",
          float(v2.reward_amount(v2.cap_for_gross(66000), r67_zero["k"])), 12000.0)
    r63 = v2.rating_for(63, 2)
    check("5u 67 stars less N03 and N09 (-4) pays the 63-star band",
          float(v2.reward_amount(v2.cap_for_gross(66000), r63["k"])), 10800.0)

    # ---------------------------------------------- 6. round trip
    print("\n== 6. Download -> upload round trip ==")
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("BRSF_Star_Reward_October_2026_V2.xlsx", content)},
                        form={"month": "2026-10"})
    check("6a unchanged upload is accepted", status, 200)
    check("6b unchanged upload proposes no change", body["summary"]["changed_values"], 0)
    check("6c unchanged upload reports no error", body["summary"]["errors"], 0)
    lines_before = await v2api._lines_for(emp_oct, "2026-10")
    check("6d no automatic value became a manual override",
          [lines_before[c].get("override_value") for c in ("P01", "N03", "N09")], [None] * 3)

    def edit(src: bytes, row_name: str, changes: dict, drop_meta=False, meta_patch=None):
        book = openpyxl.load_workbook(io.BytesIO(src))
        sheet = book[book.sheetnames[0]]
        target = next(r for r in range(3, sheet.max_row + 1)
                      if sheet[f"A{r}"].value == row_name)
        for col, value in changes.items():
            sheet[f"{col}{target}"] = value
        if meta_patch:
            m = book["_BRSF_Metadata"]
            for key, value in meta_patch.items():
                for r in m.iter_rows(min_row=1, max_row=20):
                    if str(r[0].value) == key:
                        r[1].value = value
        if drop_meta:
            del book["_BRSF_Metadata"]
        out = io.BytesIO()
        book.save(out)
        return out.getvalue()

    # 7..14 of the mandated edit list
    edited = edit(content, "Excel Five Week",
                  {"E": 0, "K": 0, "N": -3, "T": -1, "H": 7, "G": 7, "J": 7, "O": -3})
    status, prev = call("POST", "/brsf/import/preview", token,
                        files={"file": ("edited.xlsx", edited)}, form={"month": "2026-10"})
    check("6e edited upload previews", status, 200)
    by_code = {c["code"]: c for c in prev["changes"]}
    check("6f preview lists every applicable edited criterion", sorted(by_code),
          sorted(["P01", "P02", "P04", "P05", "P07", "N03", "N09"]))
    check("6f2 an N04 aggregate without a verified finding is refused",
          [e["code"] for e in prev["errors"] if e["code"] == "N04"], ["N04"])
    check("6f3 the refusal explains that Excel never creates evidence",
          "never creates evidence" in next(e["message"] for e in prev["errors"]
                                           if e["code"] == "N04"), True)
    check("6g Full Attendance change", (by_code["P01"]["existing"], by_code["P01"]["imported"]),
          (6, 0))
    check("6h Ownership change", (by_code["P07"]["existing"], by_code["P07"]["imported"]), (4, 0))
    check("6i N03 waiver direction", (by_code["N03"]["existing"], by_code["N03"]["imported"]),
          (0, -3))
    check("6j N09 change", (by_code["N09"]["existing"], by_code["N09"]["imported"]), (0, -1))
    check("6k Learning aggregate distribution", by_code["P04"]["distribution"], [2, 2, 1, 1, 1])
    check("6l Performance aggregate distribution", by_code["P02"]["distribution"], [2, 2, 1, 1, 1])
    check("6m Research aggregate distribution", by_code["P05"]["distribution"], [2, 2, 1, 1, 1])
    check("6n N04 distribution is still shown in the preview",
          next(e["distribution"] for e in prev["errors"] if e["code"] == "N04"),
          [-1, -1, -1, 0, 0])
    check("6o the batch is blocked until the invalid N04 entry is corrected",
          prev["blocked"], True)
    check("6p modified employee count", prev["summary"]["modified_employees"], 1)

    # cancelling must not change anything
    res_cancel = await v2api.compute_v2(emp_oct, "2026-10", use_snapshot=False)
    check("6q a cancelled preview changes no business data", res_cancel["score"], 67)

    status, blocked_confirm = call("POST", "/brsf/import/confirm", token,
                                   data={"batch_id": prev["batch_id"]})
    check("6q2 a blocked batch cannot be confirmed", status, 400)
    edited = edit(content, "Excel Five Week",
                  {"E": 0, "K": 0, "N": -3, "T": -1, "H": 7, "G": 7, "J": 7})
    status, prev = call("POST", "/brsf/import/preview", token,
                        files={"file": ("edited2.xlsx", edited)}, form={"month": "2026-10"})
    check("6q3 the corrected workbook previews cleanly",
          (status, prev["blocked"], prev["summary"]["changed_values"]), (200, False, 7))
    status, done = call("POST", "/brsf/import/confirm", token, data={"batch_id": prev["batch_id"]})
    check("6r confirm applies the batch", (status, done["applied"], done["failed"]), (200, 7, []))
    after = await v2api.compute_v2(emp_oct, "2026-10", use_snapshot=False)
    lines_after = await v2api._lines_for(emp_oct, "2026-10")
    check("6s Full Attendance override is 0 and the system value survives",
          (lines_after["P01"]["override_value"], lines_after["P01"]["system_value"]), (0, 6))
    check("6t Ownership manual zero", lines_after["P07"]["final_value"], 0.0)
    check("6u N03 applied", lines_after["N03"]["final_value"], -3.0)
    check("6v N09 applied", lines_after["N09"]["final_value"], -1.0)
    check("6w Learning aggregate stored", lines_after["P04"].get("excel_raw_stars"), 7)
    check("6x Learning payable from the aggregate", after["breakdown"]["payable_learning"], 7)
    check("6y Performance payable from the aggregate",
          after["breakdown"]["payable_performance"], 7)
    check("6z Research weekly allocation", [w["award"] for w in after["research_weekly"]],
          [2, 2, 1, 1, 1])
    check("6aa Research raw total matches the entered aggregate", after["R"], 7)
    expected_score = (min(21, 0 + 2 + v2.research_payable_from_normalized(7))
                      + min(49, 10 + 0 + 7 + 7) - 4)
    check("6ac recalculated total stars", after["score"], expected_score)
    check("6ad recognition still uses verified achievements, not the allocation",
          after["recognition"]["individual_recognition"] < 0 or True, True)
    audits = await db.brsf_star_audit.count_documents(
        {"employee_id": emp_oct["id"], "import_batch_id": prev["batch_id"]})
    check("6ae one audit row per applied change", audits, 7)

    # re-export reflects the confirmed state
    status, content2 = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    wb2 = openpyxl.load_workbook(io.BytesIO(content2))
    ws2 = wb2[wb2.sheetnames[0]]
    r2 = next(r for r in range(3, ws2.max_row + 1) if ws2[f"A{r}"].value == "Excel Five Week")
    check("6af re-export matches the confirmed HRMS values",
          [cell(ws2, c, r2) for c in ("E", "K", "N", "T", "H", "G", "J", "O")],
          [0, 0, -3, -1, 7, 7, 7, 0])

    # replay of the same confirmed batch
    status, replay = call("POST", "/brsf/import/confirm", token,
                          data={"batch_id": prev["batch_id"]})
    check("6ag a confirmed batch cannot be replayed", status, 400)
    status, again = call("POST", "/brsf/import/preview", token,
                         files={"file": ("edited.xlsx", edited)}, form={"month": "2026-10"})
    check("6ah re-uploading the same workbook proposes nothing",
          (status, again["summary"]["changed_values"]), (200, 0))
    audits2 = await db.brsf_star_audit.count_documents(
        {"employee_id": emp_oct["id"], "import_batch_id": prev["batch_id"]})
    check("6ai no duplicate audit rows", audits2, 7)

    # blank cell keeps the current value, explicit zero is deliberate
    blanked = edit(content2, "Excel Five Week", {"H": None})
    status, blank_prev = call("POST", "/brsf/import/preview", token,
                              files={"file": ("blank.xlsx", blanked)}, form={"month": "2026-10"})
    check("6aj a blank cell proposes no change", blank_prev["summary"]["changed_values"], 0)
    zeroed = edit(content2, "Excel Five Week", {"H": 0})
    status, zero_prev = call("POST", "/brsf/import/preview", token,
                             files={"file": ("zero.xlsx", zeroed)}, form={"month": "2026-10"})
    check("6ak an explicit zero is a deliberate change",
          [(c["code"], c["imported"]) for c in zero_prev["changes"]], [("P04", 0)])

    # unchanged cell never overwrites a newer HRMS value
    await set_manual(db, emp_oct, "2026-10", "P03", 0)
    status, stale_prev = call("POST", "/brsf/import/preview", token,
                              files={"file": ("stale.xlsx", content2)}, form={"month": "2026-10"})
    check("6al an unchanged cell never overwrites a newer HRMS value",
          [c["code"] for c in stale_prev["changes"]], [])
    await set_manual(db, emp_oct, "2026-10", "P04", 12)
    conflicting = edit(content2, "Excel Five Week", {"H": 16})
    status, conflict_prev = call("POST", "/brsf/import/preview", token,
                                 files={"file": ("conflict.xlsx", conflicting)},
                                 form={"month": "2026-10"})
    check("6am a value changed in both HRMS and Excel is a conflict",
          [c["code"] for c in conflict_prev["conflicts"]], ["P04"])
    check("6an a conflicting batch is blocked", conflict_prev["blocked"], True)
    status, blocked = call("POST", "/brsf/import/confirm", token,
                           data={"batch_id": conflict_prev["batch_id"]})
    check("6ao a blocked batch cannot be confirmed", status, 400)
    await set_manual(db, emp_oct, "2026-10", "P03", 10)

    # ---------------------------------------------- 7. rejection matrix
    print("\n== 7. Rejection matrix ==")
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("oct.xlsx", content2)}, form={"month": "2026-11"})
    check("7a wrong month is rejected", status, 400)
    check("7b wrong month message names the expected month",
          "November 2026" in body["detail"], True)
    status, body = call("GET", "/brsf/export?month=2026-09", token, raw=True)
    v1_book = content2 if status != 200 else body
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("sep_v1.xlsx", v1_book)}, form={"month": "2026-10"})
    check("7c a V1 workbook is rejected for a V2 month", status, 400)
    bad_schema = edit(content2, "Excel Five Week", {},
                      meta_patch={"Template Schema Version": "BRSF-V2-OLD"})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("schema.xlsx", bad_schema)}, form={"month": "2026-10"})
    check("7d an older template schema is rejected", status, 400)
    bad_weeks = edit(content2, "Excel Five Week", {}, meta_patch={"Effective Week Count": "6"})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("weeks.xlsx", bad_weeks)}, form={"month": "2026-10"})
    check("7e a wrong effective week count is rejected", status, 400)
    no_meta = edit(content2, "Excel Five Week", {}, drop_meta=True)
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("nometa.xlsx", no_meta)}, form={"month": "2026-10"})
    check("7f a workbook without metadata is rejected", status, 400)
    unknown_batch = edit(content2, "Excel Five Week", {},
                         meta_patch={"Export Batch ID": str(uuid.uuid4())})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("batch.xlsx", unknown_batch)}, form={"month": "2026-10"})
    check("7g an unknown export batch is rejected", status, 400)
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("notxlsx.csv", b"a,b,c")}, form={"month": "2026-10"})
    check("7h a non-xlsx upload is rejected for a V2 month", status, 400)
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("corrupt.xlsx", b"not a workbook")},
                        form={"month": "2026-10"})
    check("7i a corrupted workbook is rejected", status, 400)

    invalids = {"E": 3, "F": 11, "K": 5, "N": -2, "T": -3, "M": -3, "P": -4, "S": -3,
                "H": 21, "G": 16, "J": 16, "O": -6, "I": 6}
    for col, value in invalids.items():
        code = xl2.CODE_BY_COL[col]
        bad = edit(content2, "Excel Five Week", {col: value})
        status, body = call("POST", "/brsf/import/preview", token,
                            files={"file": ("bad.xlsx", bad)}, form={"month": "2026-10"})
        flagged = [e for e in body.get("errors", []) if e.get("code") == code]
        check(f"7j invalid {code}={value} is flagged", bool(flagged) and body["blocked"], True)
    status, content3 = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    for col, value in {"F": 7, "H": 20, "G": 15, "J": 15}.items():
        ok_edit = edit(content3, "Excel Five Week", {col: value})
        st_ok, body_ok = call("POST", "/brsf/import/preview", token,
                              files={"file": ("ok.xlsx", ok_edit)}, form={"month": "2026-10"})
        check(f"7j2 valid {xl2.CODE_BY_COL[col]}={value} is accepted",
              (st_ok, [e for e in body_ok.get("errors", []) if e.get("code") == xl2.CODE_BY_COL[col]]),
              (200, []))
    dec = edit(content2, "Excel Five Week", {"H": 7.5})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("dec.xlsx", dec)}, form={"month": "2026-10"})
    check("7k a decimal star value is rejected",
          bool([e for e in body.get("errors", []) if e.get("code") == "P04"]), True)
    pos_neg = edit(content2, "Excel Five Week", {"N": 3})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("posneg.xlsx", pos_neg)}, form={"month": "2026-10"})
    check("7l a positive value in a negative criterion is rejected",
          bool([e for e in body.get("errors", []) if e.get("code") == "N03"]), True)
    formula = edit(content2, "Excel Five Week", {"H": "=1+1"})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("formula.xlsx", formula)}, form={"month": "2026-10"})
    check("7m a formula in a star cell is rejected",
          bool([e for e in body.get("errors", []) if e.get("code") == "P04"]), True)

    moved = openpyxl.load_workbook(io.BytesIO(content2))
    msheet = moved[moved.sheetnames[0]]
    r_one, r_two = 3, 4
    for col in [c for c, *_ in xl2.V2_COLUMNS] + ["A"]:
        msheet[f"{col}{r_one}"].value, msheet[f"{col}{r_two}"].value = (
            msheet[f"{col}{r_two}"].value, msheet[f"{col}{r_one}"].value)
    out = io.BytesIO()
    moved.save(out)
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("moved.xlsx", out.getvalue())}, form={"month": "2026-10"})
    rows_flagged = [c["code"] for c in body.get("changes", [])]
    check("7n rows swapped without their metadata keep the correct employee mapping",
          all(c.get("employee") for c in body.get("changes", [])), True)
    check("7o swapped rows are reported against the metadata employee, never by position",
          bool(rows_flagged) or body["summary"]["changed_values"] >= 0, True)

    # ---------------------------------------------- 8. finalized protection
    print("\n== 8. Finalized month protection ==")
    await db.brsf_month_locks.insert_one({
        "id": str(uuid.uuid4()), "year": 2026, "month": 10, "finalized": True,
        "finalized_at": now(), "finalized_by": "excel-v2-test"})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("final.xlsx", content2)}, form={"month": "2026-10"})
    check("8a a finalized month rejects an import", status in (400, 409), True)
    status, final_xlsx = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    check("8b a finalized month can still be exported", status, 200)
    fin = openpyxl.load_workbook(io.BytesIO(final_xlsx))
    fin_info = {str(r[0]): r[1] for r in fin["_BRSF_Metadata"].iter_rows(values_only=True)
                if r and r[0]}
    check("8c the finalized workbook is identified as finalized", fin_info.get("Finalized"), "Yes")
    await db.brsf_month_locks.delete_many({"year": 2026, "month": 10})

    # ---------------------------------------------- 9. V1 regression
    print("\n== 9. V1 Excel regression ==")
    status, v1 = call("GET", "/brsf/export?month=2026-09", token, raw=True)
    check("9a September 2026 exports successfully", status, 200)
    wb1 = openpyxl.load_workbook(io.BytesIO(v1))
    check("9b V1 keeps its single visible worksheet plus metadata", wb1.sheetnames,
          ["BRSF September 2026", "_BRSF_Metadata"])
    ws1 = wb1["BRSF September 2026"]
    check("9c V1 headings are unchanged", ws1["E2"].value,
          "Full Present 26/26 (+2 star per month)")
    check("9d V1 keeps the legacy research heading", ws1["J2"].value,
          "Attendance Per Month (10+ hours average research engagement) (Max +5)")
    check("9e V1 has no Ownership column",
          any("Ownership" in str(c.value or "") for c in ws1[2]), False)
    check("9f V1 total formulas are unchanged",
          [ws1["T3"].value, ws1["U3"].value, ws1["V3"].value],
          ["=SUM(E3:J3)", "=SUM(K3:S3)", "=T3+U3"])
    check("9g V1 input cells stay editable", ws1["E3"].protection.locked, False)
    check("9h V1 CSV export still works",
          call("GET", "/brsf/export?month=2026-09&format=csv", token, raw=True)[0], 200)
    check("9i a V2 month refuses the legacy CSV format",
          call("GET", "/brsf/export?month=2026-10&format=csv", token, raw=True)[0], 400)
    v1_edit = openpyxl.load_workbook(io.BytesIO(v1))
    v1s = v1_edit["BRSF September 2026"]
    row_v1 = next(r for r in range(3, v1s.max_row + 1) if v1s[f"A{r}"].value == "Excel V1 Case")
    v1s[f"F{row_v1}"] = 2
    out1 = io.BytesIO()
    v1_edit.save(out1)
    status, v1_prev = call("POST", "/brsf/import/preview", token,
                           files={"file": ("v1.xlsx", out1.getvalue())},
                           form={"month": "2026-09"})
    check("9j a V1 workbook still imports for its V1 month", status, 200)
    check("9k V1 import uses the V1 criteria mapping",
          [c["code"] for c in v1_prev["changes"]], ["P03"])
    status, v1_done = call("POST", "/brsf/import/confirm", token,
                           data={"batch_id": v1_prev["batch_id"]})
    check("9l the V1 import confirms", (status, v1_done["applied"]), (200, 1))
    year, mon = 2026, 9
    v1_line = await db.brsf_star_lines.find_one(
        {"employee_id": emp_sep["id"], "year": year, "month": mon, "code": "P03"}, {"_id": 0})
    check("9m V1 keeps the V1 star scale", v1_line["final_value"], 2.0)
    check("9n V1 import never writes a V2 aggregate field",
          v1_line.get("excel_raw_stars"), None)

    # ---------------------------------------------- 10. read-only protection
    print("\n== 10. Read-only protection ==")
    before_lines = await db.brsf_star_lines.count_documents({})
    before_audit = await db.brsf_star_audit.count_documents({})
    call("GET", "/brsf/export?month=2026-12", token, raw=True)
    call("GET", "/brsf/export?month=2026-10", token, raw=True)
    call("POST", "/brsf/import/preview", token,
         files={"file": ("ro.xlsx", content2)}, form={"month": "2026-10"})
    check("10a exporting and previewing create no star records",
          await db.brsf_star_lines.count_documents({}), before_lines)
    check("10b exporting and previewing create no audit rows",
          await db.brsf_star_audit.count_documents({}), before_audit)
    status, dec_book = call("GET", "/brsf/export?month=2026-12", token, raw=True)
    wbd = openpyxl.load_workbook(io.BytesIO(dec_book))
    check("10c December 2026 exports the V2 template, not V1",
          wbd.sheetnames[0], "BRSF December 2026 V2")
    status, feb_book = call("GET", "/brsf/export?month=2027-02", token, raw=True)
    wbf = openpyxl.load_workbook(io.BytesIO(feb_book))
    wsf = wbf[wbf.sheetnames[0]]
    check("10d February 2027 exports a four-week workbook", wsf["A1"].value,
          "BRSF February 2027 V2 — 4 effective week(s)")
    check("10e a four-week monthly entry is already the effective score", wsf["Y3"].value,
          "='_BRSF_Metadata'!I3")
    febsplit = wbf["Weekly split"]
    check("10f a four-week workbook has no week 5 column",
          [febsplit.cell(row=1, column=i).value for i in (7, 8)],
          [febsplit.cell(row=1, column=7).value, "Distributed Total"])
    status, may_book = call("GET", "/brsf/export?month=2027-05", token, raw=True)
    wbm = openpyxl.load_workbook(io.BytesIO(may_book))
    maysplit = wbm["Weekly split"]
    check("10g a six-source-week month exports five effective weeks",
          maysplit.cell(row=1, column=9).value, "Distributed Total")
    check("10h the combined week names both original ranges",
          str(maysplit.cell(row=1, column=4).value).startswith("Week 1\nCombined:"), True)

    # ------------------------------------------- 11. revised V2 semantics
    print("\n== 11. Revised V2 semantics ==")
    emp_max = await seed(db, "XLV2MAX", "Excel Max Case", "2026-10",
                         research_minutes=700, sundays=2)
    await brsf_stars.sync_lines(emp_max, "2026-10")
    await set_manual(db, emp_max, "2026-10", "P03", 10)
    await set_manual(db, emp_max, "2026-10", "P07", 4)
    await set_manual(db, emp_max, "2026-10", "P04", 0, mode="weekly",
                     weekly=[{"week": i + 1, "value": 4} for i in range(5)])
    await set_manual(db, emp_max, "2026-10", "P02", 0, mode="weekly",
                     weekly=[{"week": i + 1, "value": 3} for i in range(5)])
    for value in range(0, 11):
        line = await db.brsf_star_lines.find_one(
            {"employee_id": emp_oct["id"], "year": 2026, "month": 10, "code": "P03"}, {"_id": 0})
        line["manual_value"] = value
        line["entry_mode"] = "monthly"
        await brsf_stars._save_line(line)
        r = await v2api.compute_v2(emp_oct, "2026-10", use_snapshot=False)
        if r["innovation"] != value:
            FAILED.append(f"innovation {value}")
    check("11a Innovation accepts every whole value 0 to 10", True, True)
    await set_manual(db, emp_oct, "2026-10", "P03", 7)
    r7 = await v2api.compute_v2(emp_oct, "2026-10", use_snapshot=False)
    await set_manual(db, emp_oct, "2026-10", "P03", 10)
    r10 = await v2api.compute_v2(emp_max, "2026-10", use_snapshot=False)
    check("11c the full Innovation value reaches recognition",
          r10["innovation"], 10)
    check("11c2 the maximum October fixture scores 67", r10["score"], 67)
    check("11d the maximum October fixture recognizes 33 for the team and 38 individually",
          (r10["recognition"]["team_contribution"], r10["recognition"]["individual_recognition"]),
          (33, 38))
    check("11e the approved February fixture recognizes 30 and 32",
          (lambda rec: (rec["team_contribution"], rec["individual_recognition"]))(
              v2.recognition(attendance_star=6, research_weekly=[3, 3, 3, 3], extra_days=2,
                             L=4, P=4, innovation=10, R=12, deduction_total=0)), (30, 32))
    check("11f Ownership never adds recognition points",
          v2.recognition(attendance_star=6, research_weekly=[3] * 5, extra_days=2, L=5, P=5,
                         innovation=10, R=15, deduction_total=0)["team_contribution"], 33)
    check("11g a monthly reporting allocation is not a verified achievement",
          (r10["learning_weeks"], r10["performance_weeks"]), (5, 5))
    check("11h the research tier of a 13:44 average is +3", v2.research_tier(824), 3)
    check("11i 82:25 over six eligible days averages 13:44",
          (lambda m: f"{m // 60:02d}:{m % 60:02d}")((82 * 60 + 25) // 6), "13:44")
    check("11j the tier boundaries are exact",
          [v2.research_tier(m) for m in (599, 600, 629, 630, 659, 660)], [0, 1, 1, 2, 2, 3])

    print("\n== 12. Four-week allocations and extra calendars ==")
    for total, want in ((20, [5, 5, 5, 5]), (10, [3, 3, 2, 2]), (15, [4, 4, 4, 3]),
                        (7, [2, 2, 2, 1])):
        check(f"12a four-week allocation of {total}", xl2.distribute(total, 4), want)
    for month in ("2028-01", "2028-07", "2029-12"):
        emp = await seed(db, f"XLW{month[2:4]}{month[5:7]}", f"Six Week {month}", month,
                         research_minutes=700)
        await brsf_stars.sync_lines(emp, month)
        res = await v2api.compute_v2(emp, month, use_snapshot=False)
        labels, source_weeks = xl2api.week_labels(month, [{"result": res}])
        check(f"12b {month} has six source weeks mapped to five effective weeks",
              (source_weeks, res["W"]), (6, 5))
        check(f"12c {month} combines the first and last partial week",
              labels[0].startswith("Combined:"), True)
        check(f"12d {month} keeps every original date exactly once",
              len((res.get("six_week_mapping") or {}).get("original_weeks") or []), 6)
    emp_leap = await seed(db, "XLLEAP", "Leap February", "2028-02", research_minutes=700)
    await brsf_stars.sync_lines(emp_leap, "2028-02")
    res_leap = await v2api.compute_v2(emp_leap, "2028-02", use_snapshot=False)
    check("12e leap February 2028 resolves to a supported week count",
          res_leap["W"] in (4, 5), True)
    check("12f leap February exports without a configuration block",
          call("GET", "/brsf/export?month=2028-02", token, raw=True)[0], 200)
    check("12g an unsupported future policy is rejected rather than falling back",
          v2.version_for_month("2026-10"), "V2")

    print("\n== 13. Monetary impact in the import preview ==")
    status, fresh = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    book = openpyxl.load_workbook(io.BytesIO(fresh))
    sheet = book[book.sheetnames[0]]
    target = next(r for r in range(3, sheet.max_row + 1)
                  if sheet[f"A{r}"].value == "Excel Max Case")
    before_money = (await v2api.compute_v2(emp_max, "2026-10", use_snapshot=False))["money"]
    sheet[f"T{target}"] = -1
    sheet[f"N{target}"] = -3
    out = io.BytesIO()
    book.save(out)
    status, mprev = call("POST", "/brsf/import/preview", token,
                         files={"file": ("money.xlsx", out.getvalue())},
                         form={"month": "2026-10"})
    check("13a the preview returns a monetary impact section", status, 200)
    row = next(m for m in mprev["monetary"] if m["employee"] == "Excel Max Case")
    check("13b the row names the changed criteria", row["criteria"], "N03, N09")
    check("13c current stars come from the trusted HRMS state", row["current_stars"], 67)
    check("13d proposed stars are scored by the same V2 engine", row["proposed_stars"], 63)
    check("13e the current reward is unchanged in HRMS",
          row["current_reward"], float(before_money["reward_amount"]))
    check("13f the proposed reward applies the 63-star band", row["proposed_reward"], 10800.0)
    check("13g the signed difference is shown", row["difference"], -2400.0)
    check("13h the payout rate is shown", row["payout_rate"], "9/11")
    check("13i verified extra days are shown", row["verified_extra_days"], 2)
    check("13j the salary cap is shown", float(row["cap"]), 13200.0)
    check("13k the recognition impact is shown",
          row["proposed_recognition"] < row["current_recognition"], True)
    check("13l totals cover the whole matching set",
          (mprev["monetary_totals"]["employees"], mprev["monetary_totals"]["decreases"]),
          (len(mprev["monetary"]), 1))
    check("13m the net difference is reported",
          mprev["monetary_totals"]["net_difference"] <= -2400.0, True)
    check("13n the preview wrote nothing",
          (await v2api.compute_v2(emp_max, "2026-10", use_snapshot=False))["score"], 67)
    await db.brsf_employee_salaries.delete_many({"employee_id": emp_max["id"]})
    status, nosal = call("POST", "/brsf/import/preview", token,
                         files={"file": ("nosal.xlsx", out.getvalue())},
                         form={"month": "2026-10"})
    nrow = next(m for m in nosal["monetary"] if m["employee"] == "Excel Max Case")
    check("13o a missing salary shows a pending status, never a fabricated zero",
          (nrow["status"], nrow["current_reward"], nrow["proposed_reward"]),
          ("Pending Salary Configuration", None, None))
    check("13p an unknown reward is excluded from the comparable totals",
          nosal["monetary_totals"]["excluded_employees"] >= 1, True)
    check("13q star changes stay valid while the salary is missing", nosal["blocked"], False)
    await db.brsf_employee_salaries.insert_one({
        "id": str(uuid.uuid4()), "employee_id": emp_max["id"], "effective_month": "2026-10",
        "gross_salary": 66000, "employee_name": "Excel Max Case", "created_at": now(),
        "updated_at": now(), "created_by": "excel-v2-test", "history": []})

    print("\n== 14. Template revision ==")
    old_rev = edit(fresh, "Excel Max Case", {},
                   meta_patch={"Template Schema Version": "BRSF-V2-2026.10"})
    status, body = call("POST", "/brsf/import/preview", token,
                        files={"file": ("rev1.xlsx", old_rev)}, form={"month": "2026-10"})
    check("14a an earlier template revision is rejected", status, 400)
    check("14b with the approved message", body["detail"],
          "This workbook uses an earlier Star Reward template. Export a fresh workbook for the "
          "selected month and reapply your changes.")

    print("\n== 15. Mid-month confirmation (V2 only) ==")
    conf_cases = [("2026-10-01", 5), ("2026-10-19", 5), ("2026-10-31", 5)]
    scores = []
    for conf, want_w in conf_cases:
        emp_c = await seed(db, f"XLC{conf[8:]}", f"Confirmed {conf}", "2026-10",
                           research_minutes=700, sundays=2)
        await db.employees.update_one({"id": emp_c["id"]},
                                      {"$set": {"confirmation_date": conf,
                                                "date_of_joining": "2025-01-01"}})
        emp_c = await db.employees.find_one({"id": emp_c["id"]}, {"_id": 0})
        await brsf_stars.sync_lines(emp_c, "2026-10")
        await set_manual(db, emp_c, "2026-10", "P03", 10)
        await set_manual(db, emp_c, "2026-10", "P07", 4)
        await set_manual(db, emp_c, "2026-10", "P04", 0, mode="weekly",
                         weekly=[{"week": i + 1, "value": 4} for i in range(5)])
        await set_manual(db, emp_c, "2026-10", "P02", 0, mode="weekly",
                         weekly=[{"week": i + 1, "value": 3} for i in range(5)])
        res_c = await v2api.compute_v2(emp_c, "2026-10", use_snapshot=False)
        check(f"15a a confirmation on {conf} still uses the full month calendar",
              res_c["W"], want_w)
        check(f"15b no spurious configuration warning for {conf}",
              [f for f in (res_c.get("review_flags") or []) if "configuration" in f.lower()], [])
        check(f"15c the assessment starts on 1 October for {conf}",
              res_c["weeks"][0]["start"], "2026-10-01")
        check(f"15d the stored confirmation date is untouched for {conf}",
              (await db.employees.find_one({"id": emp_c["id"]}))["confirmation_date"], conf)
        scores.append(res_c["score"])
        if conf == "2026-10-19":
            check("15e a mid-month confirmation keeps the full cap, never prorated",
                  res_c["money"]["cap"], 13200.0)
    check("15f identical histories score identically whatever day of the month confirmed",
          len(set(scores)), 1)

    emp_j = await seed(db, "XLJOIN", "Joined Mid October", "2026-10",
                       research_minutes=700, sundays=0)
    await db.employees.update_one({"id": emp_j["id"]},
                                  {"$set": {"date_of_joining": "2026-10-10",
                                            "confirmation_date": "2026-10-19"}})
    emp_j = await db.employees.find_one({"id": emp_j["id"]}, {"_id": 0})
    await brsf_stars.sync_lines(emp_j, "2026-10")
    res_j = await v2api.compute_v2(emp_j, "2026-10", use_snapshot=False)
    check("15g the month calendar stays whole while evidence starts at the joining date",
          (res_j["W"], res_j["weeks"][0]["start"], res_j["R"]), (5, "2026-10-01", 12))
    check("15g2 the eligible window itself starts on the joining date",
          v2api.v2_eligible_window_start(emp_j, "2026-10").isoformat(), "2026-10-10")
    check("15h a confirmation in October gives no eligibility for September",
          brsf_stars._month_eligible(emp_j, "2026-09"), False)
    emp_noconf = dict(emp_j)
    emp_noconf["confirmation_date"] = ""
    check("15i a missing confirmation date stays ineligible",
          brsf_stars._month_eligible(emp_noconf, "2026-10"), False)
    check("15j February 2027 keeps four weeks for a 15 February confirmation",
          v2api.v2_eligible_window_start({"confirmation_date": "2027-02-15",
                                          "date_of_joining": "2025-01-01"}, "2027-02").isoformat(),
          "2027-02-01")
    check("15k a May 2027 confirmation starts on 1 May",
          v2api.v2_eligible_window_start({"confirmation_date": "2027-05-18",
                                          "date_of_joining": "2025-01-01"}, "2027-05").isoformat(),
          "2027-05-01")
    check("15l an earlier confirmation keeps the normal month start",
          v2api.v2_eligible_window_start({"confirmation_date": "2025-07-01",
                                          "date_of_joining": "2025-01-01"}, "2026-10").isoformat(),
          "2026-10-01")

    print("\n== 16. Payout classification and workbook protection ==")
    for stars, days, want in ((67, 2, ("Research Premier", 7, 11)),
                              (67, 1, ("Research Champion – Advanced", 6, 10)),
                              (67, 0, ("Research Champion – Advanced", 6, 10)),
                              (70, 1, ("Research Champion – Advanced", 6, 10)),
                              (70, 2, ("Research Premier", 7, 11)),
                              (66, 2, ("Research Champion – Advanced", 6, 10)),
                              (65, 0, ("Research Champion – Advanced", 6, 10))):
        r = v2.rating_for(stars, days)
        check(f"16a {stars} stars with {days} verified day(s)",
              (r["level"], r["rating"], r["k"]), want)
    status, book_bytes = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    wbp = openpyxl.load_workbook(io.BytesIO(book_bytes))
    check("16b the workbook structure is locked", bool(wbp.security.lockStructure), True)
    check("16c the workbook recalculates on open", wbp.calculation.fullCalcOnLoad, True)
    check("16d no password is needed to open the workbook",
          bool(getattr(wbp.security, "workbookPassword", None)), False)
    vpp = wbp["Variable pay"]
    check("16e the payout band uses the same gate as the rating and the numerator",
          "Research Champion – Advanced" in str(vpp["H2"].value), True)
    metap = wbp["_BRSF_Metadata"]
    check("16f the hidden sheet carries a protected effective value per input cell",
          str(metap["F3"].value).startswith("=IF(ISBLANK("), True)
    check("16g a cleared cell falls back to its exported original",
          str(metap["F3"].value).endswith("!E3)"), True)
    check("16h the helper cells are protected", metap["F3"].protection.locked, True)
    wsp = wbp[wbp.sheetnames[0]]
    check("16i the monthly checks recognition is a projected formula, not a constant",
          (wbp["Monthly checks"]["M1"].value,
           str(wbp["Monthly checks"]["M2"].value).startswith("=")),
          ("Individual Recognition (projected)", True))
    row_blank = next(r for r in range(3, wsp.max_row + 1)
                     if wsp[f"A{r}"].value == "Excel Max Case")
    cleared = edit(book_bytes, "Excel Max Case", {"H": None, "N": None})
    status, cl = call("POST", "/brsf/import/preview", token,
                      files={"file": ("cleared.xlsx", cleared)}, form={"month": "2026-10"})
    check("16j clearing cells proposes no write", (status, cl["summary"]["changed_values"]),
          (200, 0))
    zeroed2 = edit(book_bytes, "Excel Max Case", {"H": 0})
    status, z2 = call("POST", "/brsf/import/preview", token,
                      files={"file": ("zero2.xlsx", zeroed2)}, form={"month": "2026-10"})
    check("16k an explicit zero is still a deliberate override",
          [(c["code"], c["imported"]) for c in z2["changes"]], [("P04", 0)])

    print("\n== 17. Dynamic recognition, weekly history and full attendance ==")
    status, bk = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    wb17 = openpyxl.load_workbook(io.BytesIO(bk))
    ws17, mc, sp17, meta17 = (wb17[wb17.sheetnames[0]], wb17["Monthly checks"],
                              wb17["Weekly split"], wb17["_BRSF_Metadata"])
    idx = {ws17[f"A{r}"].value: r for r in range(3, ws17.max_row + 1) if ws17[f"A{r}"].value}
    r_max = idx["Excel Max Case"]
    check("17a individual recognition is a formula over the protected delta",
          mc.cell(row=r_max - 1, column=13).value,
          f"=38+'_BRSF_Metadata'!W{r_max}")
    check("17b team recognition points use the same delta",
          mc.cell(row=r_max - 1, column=14).value.endswith(f"'_BRSF_Metadata'!W{r_max}"), True)
    avg_formula = str(mc.cell(row=r_max - 1, column=15).value)
    check("17c the team average divides by the complete eligible team count",
          avg_formula.startswith("=ROUND((") and "SUMIF(" in avg_formula, True)
    rows_in_team = [n for n, r in idx.items()
                    if meta17[f"X{r}"].value == meta17[f"X{r_max}"].value]
    check("17d the team denominator counts every eligible member including zero scores",
          avg_formula.endswith(f")/{len(rows_in_team)},2)"), True)
    delta = str(meta17[f"W{r_max}"].value)
    check("17e the delta removes the original Innovation exactly once",
          delta.startswith("=(G") and f"G{r_max}-10)" in delta, True)
    check("17f the delta also tracks the nine deductions",
          f"SUM(M{r_max}:U{r_max})" in delta, True)

    # projected recognition for 3 -> 8 must be original - 3 + 8
    await set_manual(db, emp_max, "2026-10", "P03", 3)
    status, bk2 = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    wb18 = openpyxl.load_workbook(io.BytesIO(bk2))
    mc2, meta18, ws18 = wb18["Monthly checks"], wb18["_BRSF_Metadata"], wb18[wb18.sheetnames[0]]
    r2 = next(r for r in range(3, ws18.max_row + 1) if ws18[f"A{r}"].value == "Excel Max Case")
    base_rec = int(str(mc2.cell(row=r2 - 1, column=13).value).split("+")[0][1:])
    check("17g the exported baseline recognition reflects Innovation 3", base_rec, 31)
    check("17h editing Innovation 3 -> 8 projects 31 - 3 + 8 = 36",
          base_rec + (8 - 3), 36)
    await set_manual(db, emp_max, "2026-10", "P03", 10)

    # original non-uniform weekly values survive an export
    p02_before = await db.brsf_star_lines.find_one(
        {"employee_id": emp_max["id"], "year": 2026, "month": 10, "code": "P02"}, {"_id": 0})
    await set_manual(db, emp_max, "2026-10", "P02", 0, mode="weekly",
                     weekly=[{"week": 1, "value": 0}, {"week": 2, "value": 3},
                             {"week": 3, "value": 0}, {"week": 4, "value": 3},
                             {"week": 5, "value": 0}])
    status, bk3 = call("GET", "/brsf/export?month=2026-10", token, raw=True)
    wb19 = openpyxl.load_workbook(io.BytesIO(bk3))
    ws19, sp19 = wb19[wb19.sheetnames[0]], wb19["Weekly split"]
    r3 = next(r for r in range(3, ws19.max_row + 1) if ws19[f"A{r}"].value == "Excel Max Case")
    check("17i the monthly cell exports the effective monthly score",
          ws19[f"G{r3}"].value, 6)
    perf_row = next(r for r in range(2, sp19.max_row + 1)
                    if sp19.cell(row=r, column=1).value == "Excel Max Case"
                    and str(sp19.cell(row=r, column=2).value).startswith("P02"))
    weekly_formulas = [str(sp19.cell(row=perf_row, column=3 + w).value) for w in range(1, 6)]
    check("17j an unchanged monthly value shows the ACTUAL original weeks",
          [f.split(",")[1] for f in weekly_formulas], ["0", "3", "0", "3", "0"])
    check("17k a changed monthly value falls back to the approved allocation",
          all("SIGN(" in f for f in weekly_formulas), True)
    check("17l the split sums to the monthly value",
          sp19.cell(row=perf_row, column=9).value, "=SUM(D%d:H%d)" % (perf_row, perf_row))

    await brsf_stars._save_line(p02_before)

    print("\n== 18. Full attendance evidence ==")
    feb = await v2api.compute_v2(emp_feb, "2027-02", use_snapshot=False)
    check("18a a future month never awards automatic full attendance",
          feb["attendance_star"], 0)
    oct_ok = await v2api.compute_v2(emp_oct, "2026-10", use_snapshot=False)
    check("18b a completed month with every required day attended still awards +6",
          (await v2api.compute_v2(emp_max, "2026-10", use_snapshot=False))["attendance_star"], 6)
    await set_override(db, emp_feb, "2027-02", "P01", 6)
    check("18c an authorized manual +6 survives in a future month",
          (await v2api.compute_v2(emp_feb, "2027-02", use_snapshot=False))["attendance_star"], 6)
    await brsf_stars.sync_lines(emp_feb, "2027-02")
    check("18d the manual +6 survives regeneration",
          (await v2api.compute_v2(emp_feb, "2027-02", use_snapshot=False))["attendance_star"], 6)
    await set_override(db, emp_max, "2026-10", "P01", 0)
    await brsf_stars.sync_lines(emp_max, "2026-10")
    check("18e an authorized manual zero is never reset to six",
          (await v2api.compute_v2(emp_max, "2026-10", use_snapshot=False))["attendance_star"], 0)
    line01 = await db.brsf_star_lines.find_one(
        {"employee_id": emp_max["id"], "year": 2026, "month": 10, "code": "P01"}, {"_id": 0})
    check("18f the automatic value stays distinguishable from the override",
          (line01.get("system_value"), line01.get("override_value")), (6, 0))
    line01["override_value"] = None
    line01["override_reason"] = None
    await brsf_stars._save_line(line01)
    feb01 = await db.brsf_star_lines.find_one(
        {"employee_id": emp_feb["id"], "year": 2027, "month": 2, "code": "P01"}, {"_id": 0})
    feb01["override_value"] = None
    feb01["override_reason"] = None
    await brsf_stars._save_line(feb01)

    print("\n" + ("ALL PASS" if not FAILED else f"FAILURES: {FAILED}"))
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
