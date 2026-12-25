#!/usr/bin/env bash
# FINAL ACCEPTANCE — API verification on the ISOLATED test DB.
# Run on freshly seeded data (seed_starv2_test.py + seed_starv2_phase2.py + seed_starv2_feb.py).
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
MONTH=2026-11
EID=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=$MONTH&search=Perfect" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["employee_id"])')
L() { curl -s -H "$A" "$B/brsf/stars?employee_id=$EID&month=$MONTH"; }
ids() { L | $PY -c "import sys,json;d=json.load(sys.stdin);print([l['id'] for l in d['lines'] if l['code']=='$1'][0])"; }
ov() { curl -s -o /dev/null -w '%{http_code}' -X PUT "$B/brsf/stars/$1/override" -H "$A" \
        -H 'Content-Type: application/json' -d "{\"value\":$2,\"reason\":\"acceptance\"}"; }
child() { curl -s -o /dev/null -w '%{http_code}' -X PUT "$B/brsf/stars/$1/child-override" -H "$A" \
        -H 'Content-Type: application/json' -d "{\"key\":\"$2\",\"value\":$3,\"note\":\"acceptance\"}"; }
week() { curl -s -o /dev/null -w '%{http_code}' -X PUT "$B/brsf/stars/$1/manual" -H "$A" \
        -H 'Content-Type: application/json' -d "{\"entry_mode\":\"weekly\",\"weekly\":[{\"week\":1,\"start\":\"2026-11-02\",\"end\":\"2026-11-07\",\"value\":$2}]}"; }
inst() { curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/stars/$1/instances" -H "$A" \
        -H 'Content-Type: application/json' -d "{\"date\":\"2026-11-18\",\"value\":$2,\"remarks\":\"acceptance\"}"; }

echo "===== 1. STRICT MANUAL OVERWRITE MATRIX ====="
P01=$(ids P01); P02=$(ids P02); P03=$(ids P03); P04=$(ids P04); P05=$(ids P05)
P06=$(ids P06); P07=$(ids P07); N01=$(ids N01); N02=$(ids N02); N03=$(ids N03)
N04=$(ids N04); N05=$(ids N05); N06=$(ids N06); N07=$(ids N07); N08=$(ids N08); N09=$(ids N09)
chk "1.01 Full Attendance accepts 0"            "$(ov $P01 0)" 200
chk "1.02 Full Attendance accepts +6"           "$(ov $P01 6)" 200
chk "1.03 Full Attendance rejects +1"           "$(ov $P01 1)" 400
chk "1.04 Full Attendance rejects +5"           "$(ov $P01 5)" 400
chk "1.05 Full Attendance rejects +7"           "$(ov $P01 7)" 400
chk "1.06 Full Attendance rejects -6"           "$(ov $P01 -6)" 400
chk "1.07 Weekly Learning accepts 0"            "$(week $P04 0)" 200
chk "1.08 Weekly Learning accepts +4"           "$(week $P04 4)" 200
chk "1.09 Weekly Learning rejects +1"           "$(week $P04 1)" 400
chk "1.10 Weekly Learning rejects +5"           "$(week $P04 5)" 400
chk "1.11 Weekly Performance accepts 0"         "$(week $P02 0)" 200
chk "1.12 Weekly Performance accepts +3"        "$(week $P02 3)" 200
chk "1.13 Weekly Performance rejects +2"        "$(week $P02 2)" 400
chk "1.14 Weekly Performance rejects +4"        "$(week $P02 4)" 400
chk "1.15 Innovation accepts 0"                 "$(ov $P03 0)" 200
chk "1.16 Innovation accepts +10"               "$(ov $P03 10)" 200
chk "1.17 Innovation accepts +5 (V2 Innovation is 0-10)" "$(ov $P03 5)" 200
chk "1.18 Innovation rejects +11"               "$(ov $P03 11)" 400
WK=$(L | $PY -c "import sys,json;d=json.load(sys.stdin);c=[l for l in d['lines'] if l['code']=='P05'][0]['system_children'];print(c[0]['key'] if c else '')")
chk "1.19 Weekly Research accepts 0"            "$(child $P05 "$WK" 0)" 200
chk "1.20 Weekly Research accepts 1"            "$(child $P05 "$WK" 1)" 200
chk "1.21 Weekly Research accepts 2"            "$(child $P05 "$WK" 2)" 200
chk "1.22 Weekly Research accepts 3"            "$(child $P05 "$WK" 3)" 200
chk "1.23 Weekly Research rejects 4"            "$(child $P05 "$WK" 4)" 400
chk "1.24 Weekly Research rejects -1"           "$(child $P05 "$WK" -1)" 400
chk "1.25 Converted Research accepts 0"         "$(ov $P05 0)" 200
chk "1.26 Converted Research accepts 10"        "$(ov $P05 10)" 200
chk "1.27 Converted Research rejects 11"        "$(ov $P05 11)" 400
chk "1.28 Converted Research rejects 7.5"       "$(ov $P05 7.5)" 400
chk "1.29 Extra Effort payable accepts 0"       "$(ov $P06 0)" 200
chk "1.30 Extra Effort payable accepts 5"       "$(ov $P06 5)" 200
chk "1.31 Extra Effort payable rejects 6"       "$(ov $P06 6)" 400
chk "1.32 Extra Effort payable rejects 2.5"     "$(ov $P06 2.5)" 400
chk "1.33 Ownership accepts 0"                  "$(ov $P07 0)" 200
chk "1.34 Ownership accepts 1"                  "$(ov $P07 1)" 200
chk "1.35 Ownership accepts 4"                  "$(ov $P07 4)" 200
chk "1.36 Ownership rejects 5"                  "$(ov $P07 5)" 400
chk "1.37 Ownership rejects 2.5"                "$(ov $P07 2.5)" 400
chk "1.38 Ownership rejects -1"                 "$(ov $P07 -1)" 400
# negative criteria — per event
N01KEY=$(L | $PY -c "import sys,json;d=json.load(sys.stdin);c=[l for l in d['lines'] if l['code']=='N01'][0]['system_children'];print(c[0]['key'] if c else 'none')")
if [ "$N01KEY" != "none" ]; then
  chk "1.39a Invalid Request event accepts -1"  "$(child $N01 "$N01KEY" -1)" 200
  chk "1.39b Invalid Request event accepts 0"   "$(child $N01 "$N01KEY" 0)" 200
  chk "1.39c Invalid Request event rejects -2"  "$(child $N01 "$N01KEY" -2)" 400
else
  echo "SKIP  1.39 (no invalid-request event in this dummy month)"
fi
chk "1.39d Invalid Request rejects an unknown event key" "$(child $N01 "leave:unknown" -1)" 404
chk "1.40 Frequency Unsafe Flag accepts 0"      "$(ov $N03 0)" 200
chk "1.41 Frequency Unsafe Flag accepts -3"     "$(ov $N03 -3)" 200
chk "1.42 Frequency Unsafe Flag rejects -1"     "$(ov $N03 -1)" 400
chk "1.43 Frequency Unsafe Flag rejects -2"     "$(ov $N03 -2)" 400
chk "1.44 Frequency Unsafe Flag rejects +3"     "$(ov $N03 3)" 400
chk "1.45 Frequent Absence accepts -3"          "$(ov $N06 -3)" 200
chk "1.46 Frequent Absence rejects -2"          "$(ov $N06 -2)" 400
chk "1.47 Frequent Absence rejects +3"          "$(ov $N06 3)" 400
chk "1.48 Fourth Late Entry accepts -1"         "$(ov $N09 -1)" 200
chk "1.49 Fourth Late Entry rejects -2"         "$(ov $N09 -2)" 400
chk "1.50 Fourth Late Entry rejects +1"         "$(ov $N09 1)" 400
N04KEY=$(L | $PY -c "import sys,json;d=json.load(sys.stdin);c=[l for l in d['lines'] if l['code']=='N04'][0]['system_children'];print(c[0]['key'] if c else '')")
chk "1.51 Short Research week accepts 0"        "$(child $N04 "$N04KEY" 0)" 200
chk "1.52 Short Research week accepts -1"       "$(child $N04 "$N04KEY" -1)" 200
chk "1.53 Short Research week rejects -2"       "$(child $N04 "$N04KEY" -2)" 400
chk "1.54 Short Research week rejects +1"       "$(child $N04 "$N04KEY" 1)" 400
chk "1.55 No Show instance accepts -3"          "$(inst $N07 -3)" 200
chk "1.56 No Show instance rejects -2"          "$(inst $N07 -2)" 400
chk "1.57 No Show instance rejects -4"          "$(inst $N07 -4)" 400
chk "1.58 No Show instance rejects +3"          "$(inst $N07 3)" 400
chk "1.59 Unsafe Conduct instance accepts -4"   "$(inst $N08 -4)" 200
chk "1.60 Unsafe Conduct instance rejects -3"   "$(inst $N08 -3)" 400
chk "1.61 Unsafe Conduct instance rejects -5"   "$(inst $N08 -5)" 400
chk "1.62 No Show parent rejects -2 (fixed -3)" "$(ov $N07 -2)" 400
chk "1.63 No Show parent accepts -3"            "$(ov $N07 -3)" 200
chk "1.64 Unsafe Conduct parent rejects -3"     "$(ov $N08 -3)" 400
chk "1.65 Unsafe Conduct parent accepts -4"     "$(ov $N08 -4)" 200
chk "1.66 Emergency Violation rejects -1"       "$(ov $N02 -1)" 400
chk "1.67 Missing Proof rejects -1"             "$(ov $N05 -1)" 400
chk "1.68 every criterion exposes an override option" \
    "$(L | $PY -c 'import sys,json;d=json.load(sys.stdin);print(all(l.get("limits") for l in d["lines"]) and len(d["lines"]))')" 16
chk "1.69 reset-override restores the system value" \
    "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/stars/$P01/reset-override" -H "$A")" 200
chk "1.70 reset child-override restores the system value" \
    "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/stars/$P05/child-override/reset" -H "$A" \
       -H 'Content-Type: application/json' -d "{\"key\":\"$WK\"}")" 200

echo
echo "===== 2. REPEATED AUTOMATIC CALCULATION ====="
ov $P01 0  >/dev/null     # Full Attendance +6 -> 0
ov $P05 9  >/dev/null     # Research payable +8 -> +9
ov $N02 0  >/dev/null     # Emergency Violation -2 -> 0 (explicit zero)
ov $N03 0  >/dev/null     # Frequency Unsafe Flag -3 -> 0
ov $N09 0  >/dev/null     # Fourth Late Entry -1 -> 0
child $N04 "$N04KEY" 0 >/dev/null   # delete one automated weekly entry
INSTID=$(L | $PY -c "import sys,json;d=json.load(sys.stdin);i=[l for l in d['lines'] if l['code']=='N08'][0]['instances'];print(i[0]['id'] if i else '')")
chk "2.0 manual instance can be deleted" \
    "$(curl -s -o /dev/null -w '%{http_code}' -X DELETE "$B/brsf/stars/$N08/instances/$INSTID" -H "$A")" 200
for i in 1 2 3; do
  curl -s -o /dev/null -X POST "$B/brsf/recalculate" -H "$A" -H 'Content-Type: application/json' \
    -d "{\"employee_id\":\"$EID\",\"month\":\"$MONTH\"}"
done
STATE=$(L | $PY -c "
import sys,json; d=json.load(sys.stdin)
m={l['code']: l for l in d['lines']}
print(int(m['P01']['override_value']), int(m['P05']['override_value']), int(m['N02']['override_value']),
      int(m['N03']['override_value']), int(m['N09']['override_value']),
      int(list(m['N04']['child_overrides'].values())[0]['value']),
      len(m['N08']['instances']), len(m['P05']['system_children']), len(m['N04']['system_children']))")
echo "STATE after 3x Auto Calculate: $STATE"
chk "2.1 all five overrides and the waived week survive repeated Auto Calculate" \
    "$(echo $STATE | awk '{print $1,$2,$3,$4,$5,$6}')" "0 9 0 0 0 0"
chk "2.2 the deleted manual instance stays deleted" "$(echo $STATE | awk '{print $7}')" 0
chk "2.3 system children are not duplicated" \
    "$(echo $STATE | awk '{print $8}')" "$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$EID?month=$MONTH" | $PY -c 'import sys,json;print(json.load(sys.stdin)["W"])')"
AUD=$(curl -s -H "$A" "$B/brsf/audit?employee_id=$EID&month=$MONTH" | $PY -c 'import sys,json;d=json.load(sys.stdin);print(len(d.get("audit", d.get("entries", []))))')
chk "2.4 modification history is retained" "$([ "$AUD" -gt 0 ] && echo yes)" yes
VP=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$EID?month=$MONTH" | $PY -c "
import sys,json; d=json.load(sys.stdin)
print(d['attendance_star'], d['breakdown']['payable_research'], d['deduction_total'],
      len(d['unsafe_flags']), d['score'], d['recognition']['individual_recognition'])")
echo "DEPENDENT values after overrides: $VP"
chk "2.5 dependent values follow the overrides (attendance 0, research 9)" \
    "$(echo $VP | awk '{print $1,$2}')" "0 9"
chk "2.6 no duplicate Unsafe Flag is generated" \
    "$(echo $VP | awk '{print $4}')" "$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$EID?month=$MONTH" | $PY -c 'import sys,json;d=json.load(sys.stdin);print(len(set(d["unsafe_flags"])))')"
curl -s -o /dev/null -X POST "$B/brsf/stars/$P01/reset-override" -H "$A"
chk "2.7 restore-to-system brings the automatic value back" \
    "$(L | $PY -c 'import sys,json;d=json.load(sys.stdin);m=[l for l in d["lines"] if l["code"]=="P01"][0];print(m["override_value"] is None and int(m["final_value"])==int(m["system_value"]))')" "True"

echo
echo "===== 4. HISTORICAL SALARY SELECTION ====="
SAL=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=$MONTH&search=Mixed" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["employee_id"])')
for M in 2026-10 2026-12 2027-02; do
  G=45000; [ "$M" = "2026-12" ] && G=55000; [ "$M" = "2027-02" ] && G=66000
  curl -s -o /dev/null -X POST "$B/brsf/v2/salaries" -H "$A" -H 'Content-Type: application/json' \
    -d "{\"employee_id\":\"$SAL\",\"effective_month\":\"$M\",\"gross_salary\":$G}"
done
for M in 2026-10 2026-11 2026-12 2027-01 2027-02; do
  R=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$SAL?month=$M" | $PY -c 'import sys,json;d=json.load(sys.stdin);print(int(d["money"]["eligible_gross"]), d["money"]["cap"], d["money"]["salary_effective_month"])')
  echo "  $M -> $R"
  case $M in
    2026-10|2026-11) chk "4.$M uses the October salary ₹45,000" "$(echo $R | awk '{print $1,$2}')" "45000 9000";;
    2026-12|2027-01) chk "4.$M uses the December salary ₹55,000" "$(echo $R | awk '{print $1,$2}')" "55000 11000";;
    2027-02) chk "4.$M uses the February salary ₹66,000" "$(echo $R | awk '{print $1,$2}')" "66000 13200";;
  esac
done
chk "4.history keeps every effective month" \
    "$(curl -s -H "$A" "$B/brsf/v2/salaries/$SAL/history" | $PY -c "import sys,json;print(len(json.load(sys.stdin)['records']))")" 3
chk "4.pending status shown when no salary applies" \
    "$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=$MONTH&search=Pending" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["configuration_status"])')" "Pending Salary Configuration"
chk "4.stars are still calculated without a salary" \
    "$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=$MONTH&search=Pending" | $PY -c 'import sys,json;r=json.load(sys.stdin)["rows"][0];print(r["score"] is not None and r["reward_amount"] is None)')" "True"

echo
echo "===== 5. ELIGIBLE EMPLOYEE WITHOUT STAR RECORDS ====="
NL=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=$MONTH&search=No%20Lines" | $PY -c 'import sys,json;r=json.load(sys.stdin)["rows"];print(r[0]["employee_id"] if r else "")')
chk "5.1 appears in the Variable Pay list" "$([ -n "$NL" ] && echo yes)" yes
chk "5.2 appears in the eligible employee list" \
    "$(curl -s -H "$A" "$B/brsf/eligible-employees?month=$MONTH" | $PY -c "import sys,json;print(any(e['id']=='$NL' for e in json.load(sys.stdin)['employees']))")" "True"
chk "5.3 appears in Employee Gross Salary" \
    "$(curl -s -H "$A" "$B/brsf/v2/salaries?month=$MONTH&limit=100" | $PY -c "import sys,json;print(any(r['employee_id']=='$NL' for r in json.load(sys.stdin)['rows']))")" "True"
chk "5.4 included in the team average" \
    "$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=$MONTH&limit=100" | $PY -c "
import sys,json; d=json.load(sys.stdin)
team=[r for r in d['rows'] if r['employee_id']=='$NL'][0]['team']
members=[r for r in d['rows'] if r['team']==team]
print(len(members) >= 2 and d['team_averages'].get(team) is not None)")" "True"
chk "5.5 included in the historical preview" \
    "$(curl -s -H "$A" "$B/brsf/v2/historical-preview?month=$MONTH" | $PY -c "import sys,json;print(any(r['employee_id']=='$NL' for r in json.load(sys.stdin)['rows']))")" "True"
chk "5.6 automatic criteria can be generated for the employee" \
    "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/recalculate" -H "$A" -H 'Content-Type: application/json' -d "{\"employee_id\":\"$NL\",\"month\":\"$MONTH\"}")" 200
chk "5.7 no manual achievement is fabricated" \
    "$(curl -s -H "$A" "$B/brsf/stars?employee_id=$NL&month=$MONTH" | $PY -c '
import sys,json; d=json.load(sys.stdin)
print(all((l["manual_value"] or 0)==0 and not l["weekly"] and not l["instances"] for l in d["lines"] if l["type"]=="manual"))')" "True"
NLP07=$(curl -s -H "$A" "$B/brsf/stars?employee_id=$NL&month=$MONTH" | $PY -c "import sys,json;print([l['id'] for l in json.load(sys.stdin)['lines'] if l['code']=='P07'][0])")
chk "5.8 manual achievements can be entered afterwards" \
    "$(curl -s -o /dev/null -w '%{http_code}' -X PUT "$B/brsf/stars/$NLP07/manual" -H "$A" -H 'Content-Type: application/json' -d '{"entry_mode":"monthly","manual_value":3}')" 200

echo
echo "===== 11. EXCEL EXPORT / IMPORT ====="
chk "11.1 salary export returns a workbook" \
    "$(curl -s -o /tmp/sal.xlsx -w '%{http_code}' -H "$A" "$B/brsf/v2/salaries/export?month=$MONTH")" 200
$PY - <<'PYX'
import openpyxl, json, os
wb = openpyxl.load_workbook('/tmp/sal.xlsx')
ws = wb.active
rows = list(ws.iter_rows(min_row=2, values_only=True))
pending = [r for r in rows if r and (r[-1] in ('Pending Salary Configuration', 'Pending') or r[4] in (None, '', 0))]
print('EXPORT rows', len(rows), 'pending included', len(pending) > 0)
PYX
chk "11.2 variable pay export returns a workbook" \
    "$(curl -s -o /tmp/vp.xlsx -w '%{http_code}' -H "$A" "$B/brsf/v2/variable-pay/export/xlsx?month=$MONTH")" 200
$PY - <<'PYX'
import openpyxl
ws = openpyxl.load_workbook('/tmp/vp.xlsx').active
head = [c.value for c in ws[3]]
need = ["Review Weeks (W)", "Raw Research (R)", "Normalized Research (N)", "Payable Research",
        "Payable Learning", "Payable Performance", "Ownership", "Eligible Gross (INR)",
        "20% Cap (INR)", "Reward Amount (INR)", "Learning Share (INR)",
        "Attendance Share (INR)", "Individual Recognition", "Team Contribution",
        "Unsafe Flags", "Configuration Status"]
missing = [h for h in need if h not in head]
print('VP columns', len(head), 'missing', missing)
vals = [c.value for c in ws[4]]
star_cols = [head.index(h) for h in ("Payable Learning", "Payable Research", "Ownership")]
print('VP stars whole', all(float(vals[i]).is_integer() for i in star_cols if vals[i] is not None))
money_cols = [head.index(h) for h in ("Reward Amount (INR)", "Learning Share (INR)")]
print('VP money two decimals', all(round(float(vals[i]), 2) == float(vals[i])
                                   for i in money_cols if vals[i] is not None))
PYX

echo "---- FINAL ACCEPTANCE (API): $pass passed, $fail failed"
