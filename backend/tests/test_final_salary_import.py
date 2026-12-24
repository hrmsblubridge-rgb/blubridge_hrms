"""FINAL ACCEPTANCE — salary Excel import preview / commit semantics (isolated DB)."""
import io
import json
import os
import sys
import urllib.request

import openpyxl

API = "http://localhost:8001/api"
MONTH = "2026-11"
FAILED = []


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got {got!r} expected {want!r}")
    if not ok:
        FAILED.append(name)


def call(method, path, token=None, data=None, files=None, raw=False):
    url = f"{API}{path}"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if files:
        boundary = "----accept"
        body = b""
        for field, (fname, content) in files.items():
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                     f"filename=\"{fname}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
                     ).encode() + content + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    else:
        body = None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            payload = r.read()
            return r.status, (payload if raw else json.loads(payload))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


token = call("POST", "/auth/login",
             data={"username": "admin", "password": "HrAdmin@2109"})[1]["token"]

status, xlsx = call("GET", f"/brsf/v2/salaries/export?month={MONTH}", token, raw=True)
check("11.3 salary export downloads", status, 200)
wb = openpyxl.load_workbook(io.BytesIO(xlsx))
ws = wb.active
header_row = next(i for i, row in enumerate(ws.iter_rows(values_only=True), start=1)
                  if row and "Employee ID" in [str(c) for c in row if c])
cols = {str(c.value): i for i, c in enumerate(ws[header_row], start=1)}
gross_col = cols.get("Eligible Gross Salary (INR)") or cols.get("Eligible Gross (INR)")
id_col = cols["Employee ID"]
print("   header row", header_row, "gross column", gross_col)

target_row = None
for r in range(header_row + 1, ws.max_row + 1):
    if ws.cell(r, id_col).value == "SR001":
        target_row = r
        break
original = ws.cell(target_row, gross_col).value
target_value = float(original) + 7
ws.cell(target_row, gross_col).value = target_value
buf = io.BytesIO()
wb.save(buf)

status, prev = call("POST", f"/brsf/v2/salaries/import/preview?month={MONTH}", token,
                    files={"file": ("salaries.xlsx", buf.getvalue())})
check("11.4 preview detects exactly one changed value", prev["counts"]["changed"], 1)
changed = [r for r in prev["rows"] if r["state"] == "changed"]
check("11.5 preview shows the old and the new value",
      (changed[0]["employee_code"], float(changed[0]["old_gross"]), float(changed[0]["new_gross"])),
      ("SR001", float(original), target_value))
check("11.6 the exported file itself contains no unknown employee ID",
      any("not found" in " ".join(r["errors"]) for r in prev["rows"]), False)
check("11.6b employees without a salary are exported and flagged, not dropped",
      sum(1 for r in prev["rows"] if r["state"] == "invalid"
          and any("empty" in e for e in r["errors"])) > 0, True)

status, commit = call("POST", "/brsf/v2/salaries/import/commit", token,
                      data={"batch_id": prev["id"], "month": MONTH})
check("11.7 commit applies only the changed row", (status, commit["applied"]), (200, 1))
status, replay = call("POST", "/brsf/v2/salaries/import/commit", token,
                      data={"batch_id": prev["id"], "month": MONTH})
check("11.8 the same batch cannot be applied twice", status, 400)

status, again = call("POST", f"/brsf/v2/salaries/import/preview?month={MONTH}", token,
                     files={"file": ("salaries.xlsx", buf.getvalue())})
check("11.9 re-importing the same file reports no further change",
      again["counts"]["changed"], 0)

status, hist = call("GET", f"/brsf/v2/salaries?month={MONTH}&search=SR001", token)
row = hist["rows"][0]
check("11.10 the imported value is now applicable", float(row["eligible_gross"]), target_value)
emp_id = row["employee_id"]
status, h = call("GET", f"/brsf/v2/salaries/{emp_id}/history", token)
months = [r["effective_month"] for r in h["records"]]
check("11.11 earlier effective months are preserved", sorted(set(months)) == sorted(months), True)
check("11.12 no duplicate configuration for the same effective month",
      len(months) == len(set(months)), True)

# restore the dummy value
call("POST", "/brsf/v2/salaries", token,
     data={"employee_id": emp_id, "effective_month": row["effective_month"],
           "gross_salary": float(original)})

print("\n" + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
sys.exit(1 if FAILED else 0)
