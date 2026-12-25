#!/usr/bin/env bash
# Star Reward V2 — Phase 2 part 2: February financial test, overwrite matrix,
# NOTE: run on freshly seeded data (T04 checks a first-time generation).
# Auto Calculate protection and eligibility without existing star lines.
set -u
B=http://localhost:8001/api
PY=python3
pass=0; fail=0
ok() { echo "PASS  $1"; pass=$((pass+1)); }
no() { echo "FAIL  $1 -> $2"; fail=$((fail+1)); }
chk() { if [ "$2" = "$3" ]; then ok "$1"; else no "$1" "got $2 expected $3"; fi }

T=$(curl -s -X POST $B/auth/login -H 'Content-Type: application/json' \
      -d '{"username":"admin","password":"HrAdmin@2109"}' | $PY -c 'import sys,json;print(json.load(sys.stdin)["token"])')
A="Authorization: Bearer $T"

# ------------------------------------------- 5 / February financial test
FEB=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2027-02&limit=50")
echo "$FEB" | $PY -c "
import sys,json; d=json.load(sys.stdin)
rows={r['custom_employee_id']: r for r in d['rows']}
for code in ('FEB2','FEB0','FEB1'):
    r=rows.get(code)
    if r: print(code, 'W',r['W'],'S',r['score'],'rating',r['rating'],'cap',r['cap'],
                'reward',r['reward_amount'],'learn',r['learning_share'],'att',r['attendance_share'],
                'L',r['payable_learning'],'P',r['payable_performance'],'R',r['R'],'N',r['N'],
                'res',r['payable_research'],'rec',r['individual_recognition'],'team',r['team_contribution'])
" > /tmp/feb.txt; cat /tmp/feb.txt
chk "T05a February W=4, 67 stars, cap 13200, reward 13200 (9240 + 3960)" \
    "$(grep -c 'FEB2 W 4 S 67 .*cap 13200 reward 13200.0 learn 9240.0 att 3960.0' /tmp/feb.txt)" 1
chk "T05b February four-week normalization L=20 P=15 R=12 N=15 payable 10" \
    "$(grep -c 'FEB2 .* L 20 P 15 R 12 N 15 res 10' /tmp/feb.txt)" 1
chk "T05c February recognition 32 individual / 30 team (Innovation counts 10)" \
    "$(grep -c 'FEB2 .* rec 32 team 30' /tmp/feb.txt)" 1
chk "T05d zero extra days → 65 stars and 12000" \
    "$(grep -c 'FEB0 W 4 S 65 .*cap 13200 reward 12000.0 learn 8400.0 att 3600.0' /tmp/feb.txt)" 1
chk "T05e one extra day → 66 stars and 12000" \
    "$(grep -c 'FEB1 W 4 S 66 .*cap 13200 reward 12000.0 learn 8400.0 att 3600.0' /tmp/feb.txt)" 1
FEB_WEEKS=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2027-02&search=FEB2" | $PY -c 'import sys,json;print(len(json.load(sys.stdin)["rows"]))')
curl -s -H "$A" "$B/brsf/v2/variable-pay/$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2027-02&search=FEB2" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["employee_id"])')?month=2027-02" \
  | $PY -c "
import sys,json; d=json.load(sys.stdin)
print('FEB_WEEK_COUNT', len(d['weeks']), [w['week'] for w in d['weeks']])
print('FEB_LEARNING_WEEKS', d['learning_weeks'])"
chk "T06 no artificial fifth week is created" \
    "$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2027-02&search=FEB2" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["W"])')" 4

# ------------------------------------------------- 24-27 overwrite matrix
EID=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2026-11&search=Perfect" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["employee_id"])')
LINES=$(curl -s -H "$A" "$B/brsf/stars?employee_id=$EID&month=2026-11")
ids() { echo "$LINES" | $PY -c "import sys,json;d=json.load(sys.stdin);print([l['id'] for l in d['lines'] if l['code']=='$1'][0])"; }
ov() { curl -s -o /dev/null -w '%{http_code}' -X PUT "$B/brsf/stars/$1/override" -H "$A" \
        -H 'Content-Type: application/json' -d "{\"value\":$2,\"reason\":\"phase2 matrix\"}"; }

chk "T24a Full Attendance override +6 accepted" "$(ov "$(ids P01)" 6)" 200
chk "T26a Full Attendance override +3 rejected" "$(ov "$(ids P01)" 3)" 400
chk "T24b Innovation override +10 accepted" "$(ov "$(ids P03)" 10)" 200
chk "T26b Innovation override +4 accepted (V2 Innovation is 0-10)" "$(ov "$(ids P03)" 4)" 200
chk "T24c Ownership override 2 accepted" "$(ov "$(ids P07)" 2)" 200
chk "T26c Ownership override 5 rejected" "$(ov "$(ids P07)" 5)" 400
chk "T26d Ownership fractional 2.5 rejected" "$(ov "$(ids P07)" 2.5)" 400
chk "T25a Emergency Violation cannot be deducted without a verified record" "$(ov "$(ids N02)" -2)" 400
chk "T26e Emergency Violation override -1 rejected" "$(ov "$(ids N02)" -1)" 400
chk "T25b Frequency Unsafe Flag override -3 accepted" "$(ov "$(ids N03)" -3)" 200
chk "T26f Frequency Unsafe Flag override -2 rejected" "$(ov "$(ids N03)" -2)" 400
inst() { curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/stars/$1/instances" -H "$A" \
          -H 'Content-Type: application/json' -d "{\"date\":\"2026-11-18\",\"value\":$2,\"remarks\":\"phase2\"}"; }
chk "T25c Unsafe Conduct instance -4 accepted" "$(inst "$(ids N08)" -4)" 200
chk "T26h Unsafe Conduct instance -3 rejected" "$(inst "$(ids N08)" -3)" 400
chk "T25e No Show instance -3 accepted" "$(inst "$(ids N07)" -3)" 200
chk "T26i No Show instance -2 rejected" "$(inst "$(ids N07)" -2)" 400
chk "T26g Unsafe Conduct parent override -3 rejected (fixed -4 per record)" "$(ov "$(ids N08)" -3)" 400
chk "T25f Unsafe Conduct parent override -4 accepted once an event exists" "$(ov "$(ids N08)" -4)" 200

chk "T25d Fourth Late Entry override -1 accepted" "$(ov "$(ids N09)" -1)" 200
chk "T27a negative criterion cannot become positive" "$(ov "$(ids N02)" 2)" 400
chk "T27b positive criterion cannot become negative" "$(ov "$(ids P01)" -6)" 400
chk "T29a explicit zero override accepted" "$(ov "$(ids N02)" 0)" 200

# 28-30 Auto Calculate must preserve the manual layer
curl -s -X POST "$B/brsf/recalculate" -H "$A" -H 'Content-Type: application/json' \
  -d "{\"employee_id\":\"$EID\",\"month\":\"2026-11\"}" -o /dev/null
AFTER=$(curl -s -H "$A" "$B/brsf/stars?employee_id=$EID&month=2026-11" | $PY -c "
import sys,json; d=json.load(sys.stdin)
m={l['code']: l for l in d['lines']}
print(float(m['N02']['override_value']), float(m['P07']['override_value']), float(m['N08']['final_value']))")
chk "T28/T29b overrides and explicit zero survive Auto Calculate" "$AFTER" "0.0 2.0 -4.0"

# child override (manually deleted automated entry) survives Auto Calculate
N04=$(ids N04)
KEY=$(curl -s -H "$A" "$B/brsf/stars?employee_id=$EID&month=2026-11" | $PY -c "
import sys,json; d=json.load(sys.stdin)
ch=[l for l in d['lines'] if l['code']=='N04'][0]['system_children']
print(ch[0]['key'] if ch else '')")
if [ -n "$KEY" ]; then
  R=$(curl -s -o /dev/null -w '%{http_code}' -X PUT "$B/brsf/stars/$N04/child-override" -H "$A" \
      -H 'Content-Type: application/json' -d "{\"key\":\"$KEY\",\"value\":0,\"note\":\"waived\"}")
  chk "T30a weekly deduction waived to zero" "$R" 200
  curl -s -X POST "$B/brsf/recalculate" -H "$A" -H 'Content-Type: application/json' \
    -d "{\"employee_id\":\"$EID\",\"month\":\"2026-11\"}" -o /dev/null
  KEPT=$(curl -s -H "$A" "$B/brsf/stars?employee_id=$EID&month=2026-11" | $PY -c "
import sys,json; d=json.load(sys.stdin)
co=[l for l in d['lines'] if l['code']=='N04'][0]['child_overrides']
print(float(list(co.values())[0]['value']) if co else 'none')")
  chk "T30b waived entry survives Auto Calculate" "$KEPT" "0.0"
else
  echo "SKIP  T30 (no N04 child in the dummy data)"
fi

# 31 dependent reward recalculated after an authorized correction
BEFORE=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$EID?month=2026-11" | $PY -c 'import sys,json;d=json.load(sys.stdin);print(d["score"],d["money"]["reward_amount"])')
curl -s -o /dev/null -X PUT "$B/brsf/stars/$(ids P07)/override" -H "$A" \
  -H 'Content-Type: application/json' -d '{"value":4,"reason":"phase2 dependent"}'
AFTER2=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$EID?month=2026-11" | $PY -c 'import sys,json;d=json.load(sys.stdin);print(d["score"],d["money"]["reward_amount"])')
echo "DEPENDENT before=[$BEFORE] after=[$AFTER2]"
chk "T31 score and reward follow an authorized correction" \
    "$([ "$BEFORE" != "$AFTER2" ] && echo changed)" changed

# --------------------------------------- 4 eligible employee with no star lines
NOLINE=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2026-11&search=No%20Lines" | $PY -c '
import sys,json; d=json.load(sys.stdin); r=d["rows"][0]
print(r["employee_id"], r["calculated"], r["W"])')
echo "NO_LINE_ROW $NOLINE"
chk "T04a an employee without star lines is still evaluated" \
    "$(echo "$NOLINE" | awk '{print $2}')" "False"
PV=$(curl -s -H "$A" "$B/brsf/v2/historical-preview?month=2026-11")
TOKEN=$(echo "$PV" | $PY -c 'import sys,json;print(json.load(sys.stdin)["preview_token"])')
echo "$PV" | $PY -c "
import sys,json; d=json.load(sys.stdin)
print('PREVIEW_NO_LINES', [r['custom_employee_id'] for r in d['rows'] if not r['has_stored_lines']])"
AP=$(curl -s -X POST "$B/brsf/v2/historical/apply" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"preview_token\":\"$TOKEN\",\"confirm\":true}")
echo "$AP" | $PY -c "import sys,json;d=json.load(sys.stdin);print('APPLY',d['applied'],'generated',d['generated_star_lines'])"
chk "T04b confirmation generates the missing automatic star lines" \
    "$(echo "$AP" | $PY -c 'import sys,json;print(json.load(sys.stdin)["generated_star_lines"] >= 1)')" "True"
chk "T04c manual achievements are never fabricated" \
    "$(curl -s -H "$A" "$B/brsf/stars?employee_id=$(echo "$NOLINE" | awk '{print $1}')&month=2026-11" | $PY -c '
import sys,json; d=json.load(sys.stdin)
print(all((l["manual_value"] or 0) == 0 and not l["weekly"] and not l["instances"]
          for l in d["lines"] if l["type"] == "manual"))')" "True"

echo "---- phase2 part2: $pass passed, $fail failed"
