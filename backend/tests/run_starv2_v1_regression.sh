#!/usr/bin/env bash
# V1 regression — a pre-October-2026 reward month must behave exactly as before.
set -u
B=http://localhost:8001/api
PY=python3
pass=0; fail=0
chk() { if [ "$2" = "$3" ]; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1 -> got $2 expected $3"; fail=$((fail+1)); fi }
T=$(curl -s -X POST $B/auth/login -H 'Content-Type: application/json' \
      -d '{"username":"admin","password":"HrAdmin@2109"}' | $PY -c 'import sys,json;print(json.load(sys.stdin)["token"])')
A="Authorization: Bearer $T"
EID=$(curl -s -H "$A" "$B/brsf/eligible-employees?month=2026-08" | $PY -c 'import sys,json;print(json.load(sys.stdin)["employees"][0]["id"])')

curl -s -X POST "$B/brsf/recalculate" -H "$A" -H 'Content-Type: application/json' \
  -d "{\"employee_id\":\"$EID\",\"month\":\"2026-08\"}" -o /dev/null
L=$(curl -s -H "$A" "$B/brsf/stars?employee_id=$EID&month=2026-08")
echo "$L" | $PY -c "
import sys,json; d=json.load(sys.stdin)
codes=sorted(l['code'] for l in d['lines'])
print('V1_CODES', len(codes), 'P07' in codes)
print('V1_LIMITS_P01', [l['limits']['parent'] for l in d['lines'] if l['code']=='P01'])
print('V1_VERSION', sorted({l['limits']['version'] for l in d['lines']}))" > /tmp/v1.txt; cat /tmp/v1.txt
chk "T01a V1 month exposes the 15 original criteria without Ownership" "$(grep -c 'V1_CODES 15 False' /tmp/v1.txt)" 1
chk "T01b V1 limits stay on the V1 scale (P01 0..2)" "$(grep -c "'max': 2" /tmp/v1.txt)" 1
chk "T01c every V1 line reports version V1" "$(grep -c "V1_VERSION ..V1" /tmp/v1.txt)" 1

ids() { echo "$L" | $PY -c "import sys,json;d=json.load(sys.stdin);print([l['id'] for l in d['lines'] if l['code']=='$1'][0])"; }
ov() { curl -s -o /dev/null -w '%{http_code}' -X PUT "$B/brsf/stars/$1/override" -H "$A" \
        -H 'Content-Type: application/json' -d "{\"value\":$2,\"reason\":\"v1 regression\"}"; }
chk "T01d V1 Full Attendance override +2 accepted" "$(ov "$(ids P01)" 2)" 200
chk "T01e V1 Full Attendance override +6 rejected" "$(ov "$(ids P01)" 6)" 400
chk "T01f V1 Innovation override +3 accepted" "$(ov "$(ids P03)" 3)" 200
chk "T01g V1 Innovation override +10 rejected" "$(ov "$(ids P03)" 10)" 400
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/stars/$(ids N08)/instances" -H "$A" \
    -H 'Content-Type: application/json' -d '{"date":"2026-08-10","value":-4,"remarks":"v1"}')
chk "T01h V1 Unsafe Conduct instance -4 accepted" "$R" 200
chk "T01i V1 parent override step rule is unchanged (-3 still allowed)" "$(ov "$(ids N08)" -3)" 200
chk "T03a V2 variable pay rejects a V1 month" \
    "$(curl -s -o /dev/null -w '%{http_code}' -H "$A" "$B/brsf/v2/variable-pay?month=2026-08")" 400
chk "T03b V2 awards reject a V1 month" \
    "$(curl -s -o /dev/null -w '%{http_code}' -H "$A" "$B/brsf/v2/awards?month=2026-09")" 400
chk "T03c V1 summary endpoint still works" \
    "$(curl -s -o /dev/null -w '%{http_code}' -H "$A" "$B/brsf/summary?month=2026-08")" 200
chk "T50 V1 Excel export still works" \
    "$(curl -s -o /dev/null -w '%{http_code}' -H "$A" "$B/brsf/export?month=2026-08")" 200
echo "---- V1 regression: $pass passed, $fail failed"
