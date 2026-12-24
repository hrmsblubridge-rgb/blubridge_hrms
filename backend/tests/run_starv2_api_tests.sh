#!/usr/bin/env bash
# Star Reward V2 — API checks on the ISOLATED test DB
set -u
B=http://localhost:8001/api
T=$(curl -s -X POST $B/auth/login -H 'Content-Type: application/json' -d '{"username":"admin","password":"HrAdmin@2109"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['token'])")
A=(-H "Authorization: Bearer $T")
EID=$(curl -s "$B/brsf/eligible-employees?month=2026-11" "${A[@]}" | python3 -c "
import sys,json;d=json.load(sys.stdin);print([e['id'] for e in d['employees'] if e['custom_employee_id']=='SR003'][0])")
echo "== V1 month must be rejected for V2 variable pay"
curl -s -o /tmp/o -w "  2026-09 -> %{http_code} " "$B/brsf/v2/variable-pay?month=2026-09" "${A[@]}"; head -c 150 /tmp/o; echo
echo "== salary list + pagination/sorting"
curl -s "$B/brsf/v2/salaries?month=2026-11&page=1&limit=2&sort_by=eligible_gross&sort_dir=desc" "${A[@]}" | python3 -c "
import sys,json;d=json.load(sys.stdin);print('  total',d['total'],'pages',d['pages'],'summary',d['summary'])
print('  page1:',[(r['custom_employee_id'],r['eligible_gross'],r['cap'],r['status']) for r in d['rows']])"
echo "== add salary for the pending employee (effective 2026-12 must NOT apply to Nov)"
curl -s -X POST "$B/brsf/v2/salaries" "${A[@]}" -H 'Content-Type: application/json' \
  -d "{\"employee_id\":\"$EID\",\"effective_month\":\"2026-12\",\"gross_salary\":60000}" | head -c 160; echo
curl -s "$B/brsf/v2/variable-pay/$EID?month=2026-11" "${A[@]}" | python3 -c "
import sys,json;d=json.load(sys.stdin);m=d['money'];print('  Nov status:',m['configuration_status'],'| gross',m['eligible_gross'])"
echo "== now add an October-effective salary (applies to Nov)"
curl -s -X POST "$B/brsf/v2/salaries" "${A[@]}" -H 'Content-Type: application/json' \
  -d "{\"employee_id\":\"$EID\",\"effective_month\":\"2026-10\",\"gross_salary\":45000}" >/dev/null
curl -s "$B/brsf/v2/variable-pay/$EID?month=2026-11" "${A[@]}" | python3 -c "
import sys,json;d=json.load(sys.stdin);m=d['money']
print('  Nov now:',m['configuration_status'],m['eligible_gross'],'cap',m['cap'],'amount',m['reward_amount'],'effective',m['salary_effective_month'])"
curl -s "$B/brsf/v2/variable-pay/$EID?month=2026-12" "${A[@]}" 2>/dev/null | python3 -c "
import sys,json
try:
  d=json.load(sys.stdin);m=d['money'];print('  Dec uses newer salary:',m['eligible_gross'],'cap',m['cap'])
except Exception as e: print('  Dec:',e)"
echo "== invalid salary inputs rejected"
for bad in '{"employee_id":"'$EID'","effective_month":"2026-13","gross_salary":1000}' '{"employee_id":"'$EID'","effective_month":"2026-10","gross_salary":-5}' '{"employee_id":"'$EID'","effective_month":"2026-10","gross_salary":"abc"}'; do
  curl -s -o /tmp/o -w "  -> %{http_code} " -X POST "$B/brsf/v2/salaries" "${A[@]}" -H 'Content-Type: application/json' -d "$bad"; head -c 110 /tmp/o; echo
done
echo "== salary history"
curl -s "$B/brsf/v2/salaries/$EID/history" "${A[@]}" | python3 -c "
import sys,json;d=json.load(sys.stdin);print('  records:',[(r['effective_month'],r['gross_salary'],r['cap']) for r in d['records']])"
echo "== exports"
curl -s -o /tmp/sal.xlsx -w "  salary xlsx -> %{http_code} " "$B/brsf/v2/salaries/export?month=2026-11" "${A[@]}"; python3 -c "
from openpyxl import load_workbook;ws=load_workbook('/tmp/sal.xlsx').active;print('rows',ws.max_row,'cols',ws.max_column)"
curl -s -o /tmp/vp.xlsx -w "  variable pay xlsx -> %{http_code} " "$B/brsf/v2/variable-pay/export/xlsx?month=2026-11" "${A[@]}"; python3 -c "
from openpyxl import load_workbook;ws=load_workbook('/tmp/vp.xlsx').active;print('rows',ws.max_row,'cols',ws.max_column)"
echo "== Excel import: edit two rows, add an invalid + duplicate row"
python3 - <<'PY'
from openpyxl import load_workbook
wb = load_workbook('/tmp/sal.xlsx'); ws = wb.active
hdr = next(r for r in range(1, 10) if str(ws.cell(row=r, column=1).value).strip() == 'Employee ID')
for r in range(hdr+1, ws.max_row+1):
    code = str(ws.cell(row=r, column=1).value)
    if code == 'SR001': ws.cell(row=r, column=6).value = 70000
    if code == 'SR002': ws.cell(row=r, column=6).value = 'not-a-number'
last = ws.max_row
ws.cell(row=last+1, column=1).value = 'SR001'; ws.cell(row=last+1, column=6).value = 70000
ws.cell(row=last+1, column=7).value = '2026-10'
ws.cell(row=last+2, column=1).value = 'NOPE9'; ws.cell(row=last+2, column=6).value = 1000
ws.cell(row=last+2, column=7).value = '2026-10'
wb.save('/tmp/sal_edit.xlsx'); print('  prepared /tmp/sal_edit.xlsx')
PY
BATCH=$(curl -s -X POST "$B/brsf/v2/salaries/import/preview?month=2026-11" "${A[@]}" -F "file=@/tmp/sal_edit.xlsx" | python3 -c "
import sys,json;d=json.load(sys.stdin)
print(json.dumps({'counts':d['counts'],'rows':[(r['employee_code'],r['state'],r['old_gross'],r['new_gross'],r['errors'][:1]) for r in d['rows']]},default=str), file=sys.stderr)
print(d['id'])")
echo "  batch=$BATCH"
curl -s -X POST "$B/brsf/v2/salaries/import/commit" "${A[@]}" -H 'Content-Type: application/json' -d "{\"batch_id\":\"$BATCH\"}" | head -c 160; echo
echo "  replay of the same batch:"
curl -s -o /tmp/o -w "  -> %{http_code} " -X POST "$B/brsf/v2/salaries/import/commit" "${A[@]}" -H 'Content-Type: application/json' -d "{\"batch_id\":\"$BATCH\"}"; head -c 110 /tmp/o; echo
echo "== historical preview is read-only"
curl -s "$B/brsf/v2/historical-preview?month=2026-11" "${A[@]}" | python3 -c "
import sys,json;d=json.load(sys.stdin);print('  read_only',d['read_only'],'counts',d['counts'])
print('  sample:',[(r['custom_employee_id'],r['old_total'],r['new_score'],r['new_rating']) for r in d['rows'][:3]])"
echo "== V2 override validation through the API"
LID=$(python3 -c "
import os,pymongo
from dotenv import load_dotenv; load_dotenv('/app/backend/.env')
db=pymongo.MongoClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
print(db.brsf_star_lines.find_one({'code':'P07'})['id'])")
for v in 4 0 5 2.5 -1; do
  curl -s -o /tmp/o -w "  ownership=$v -> %{http_code} " -X PUT "$B/brsf/stars/$LID/override" "${A[@]}" -H 'Content-Type: application/json' -d "{\"value\":$v,\"reason\":\"test\"}"; head -c 90 /tmp/o; echo
done
P05=$(python3 -c "
import os,pymongo
from dotenv import load_dotenv; load_dotenv('/app/backend/.env')
db=pymongo.MongoClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
print(db.brsf_star_lines.find_one({'code':'P05'})['id'])")
for v in 10 11; do
  curl -s -o /tmp/o -w "  payable research=$v -> %{http_code} " -X PUT "$B/brsf/stars/$P05/override" "${A[@]}" -H 'Content-Type: application/json' -d "{\"value\":$v,\"reason\":\"t\"}"; head -c 90 /tmp/o; echo
done
echo "  weekly research child override 0..3:"
for v in 3 4; do
  curl -s -o /tmp/o -w "  week award=$v -> %{http_code} " -X PUT "$B/brsf/stars/$P05/child-override" "${A[@]}" -H 'Content-Type: application/json' -d "{\"key\":\"week:2026-11-02\",\"value\":$v,\"note\":\"t\"}"; head -c 90 /tmp/o; echo
done
echo "== non-admin denial"
curl -s -o /tmp/o -w "  anonymous variable-pay -> %{http_code}\n" "$B/brsf/v2/variable-pay?month=2026-11"
echo "== employee Star Reward module default"
curl -s "$B/settings/module-visibility" "${A[@]}" | python3 -c "
import sys,json;d=json.load(sys.stdin)
rows=d if isinstance(d, list) else (d.get('modules') or d.get('settings') or [])
print('  ', [(m.get('module_key'),m.get('enabled')) for m in rows if m.get('module_key')=='star_reward'])"
