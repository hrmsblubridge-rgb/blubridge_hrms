#!/usr/bin/env bash
# Star Reward V2 — Phase 2 API checks on the ISOLATED test DB.
set -u
B=http://localhost:8001/api
PY=python3
pass=0; fail=0
ok() { echo "PASS  $1"; pass=$((pass+1)); }
no() { echo "FAIL  $1 -> $2"; fail=$((fail+1)); }
chk() { if [ "$2" = "$3" ]; then ok "$1"; else no "$1" "got $2 expected $3"; fi }

T=$(curl -s -X POST $B/auth/login -H 'Content-Type: application/json' \
      -d '{"username":"admin","password":"HrAdmin@2109"}' | $PY -c 'import sys,json;print(json.load(sys.stdin)["token"])')
ET=$(curl -s -X POST $B/auth/login -H 'Content-Type: application/json' \
      -d '{"username":"sr001","password":"Employee@2109"}' | $PY -c 'import sys,json;print(json.load(sys.stdin)["token"])')
A="Authorization: Bearer $T"; EA="Authorization: Bearer $ET"
echo "== tokens: admin=${#T} employee=${#ET}"

# ---------------------------------------------------------------- 32-36 awards
AW=$(curl -s -H "$A" "$B/brsf/v2/awards?month=2026-11")
echo "$AW" | $PY -c "
import sys,json; d=json.load(sys.stdin)
ind={ (r['custom_employee_id'], r['award_key']): r for r in d['individual'] }
print('CATALOGUE', len(d['catalogue']['individual']), len(d['catalogue']['team']))
print('SR001_commitment', ind[('SR001','research_commitment')]['eligible'])
print('SR001_learning', ind[('SR001','learning_champion')]['eligible'])
print('SR004_commitment', ind[('SR004','research_commitment')]['eligible'])
print('SR004_review', bool(ind[('SR004','research_commitment')]['review_note']))
print('TEAM_KEYS', sorted({r['award_key'] for r in d['team']}))
print('EXCELLENCE', [ (r['subject'], r['eligible']) for r in d['team'] if r['award_key']=='team_excellence'])
" > /tmp/aw.txt; cat /tmp/aw.txt
chk "T32 Research Commitment eligible for the 11h employee" "$(grep -c 'SR001_commitment True' /tmp/aw.txt)" 1
chk "T32b Learning Champion eligible for all weeks completed" "$(grep -c 'SR001_learning True' /tmp/aw.txt)" 1
chk "T32c incomplete research evidence raises a review note" "$(grep -c 'SR004_review True' /tmp/aw.txt)" 1

SR001=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2026-11&search=Perfect" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["employee_id"])')
R=$(curl -s -o /tmp/r.json -w '%{http_code}' -X POST "$B/brsf/v2/awards/approve" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"scope\":\"individual\",\"award_key\":\"research_commitment\",\"subject_id\":\"$SR001\",\"subject\":\"Perfect Eleven\",\"eligible\":true}")
chk "T33 approve an individual award" "$R" 200
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/awards/approve" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"scope\":\"individual\",\"award_key\":\"research_commitment\",\"subject_id\":\"$SR001\"}")
chk "T36 duplicate award approval rejected" "$R" 400
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/awards/approve" -H "$A" -H 'Content-Type: application/json' \
   -d '{"month":"2026-11","scope":"team","award_key":"research_publish","subject_id":"Alpha","subject":"Alpha"}')
chk "T35a Research Publish without an amount rejected" "$R" 400
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/awards/approve" -H "$A" -H 'Content-Type: application/json' \
   -d '{"month":"2026-11","scope":"team","award_key":"research_publish","subject_id":"Alpha","subject":"Alpha","amount":15000}')
chk "T35b Research Publish with a management amount approved" "$R" 200
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/awards/approve" -H "$A" -H 'Content-Type: application/json' \
   -d '{"month":"2026-11","scope":"team","award_key":"team_excellence","subject_id":"Alpha","subject":"Alpha","eligible":true}')
chk "T34 approve a team award" "$R" 200
curl -s -H "$A" "$B/brsf/v2/awards/history?month=2026-11" | $PY -c "
import sys,json; h=json.load(sys.stdin)['history']
print('HISTORY', len(h), sorted(r['award_key'] for r in h), [r['amount'] for r in h if r['award_key']=='research_publish'])"

# ------------------------------------------------------------ 37 escalations
curl -s -H "$A" "$B/brsf/v2/alerts?month=2027-01" | $PY -c "
import sys,json; d=json.load(sys.stdin)
rules=sorted({a['rule'] for a in d['alerts']})
print('ALERT_RULES', rules)
print('FLAGS', [a['flag_count'] for a in d['alerts']])
" > /tmp/al.txt; cat /tmp/al.txt
chk "T37 all three escalation thresholds detected" \
    "$(grep -c "ALERT_RULES \['counselling', 'formal_warning', 'management_review'\]" /tmp/al.txt)" 1
SR005=$(curl -s -H "$A" "$B/brsf/v2/alerts?month=2027-01" | $PY -c 'import sys,json;print(json.load(sys.stdin)["alerts"][0]["employee_id"])')
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/alerts/acknowledge" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2027-01\",\"employee_id\":\"$SR005\",\"rule\":\"counselling\",\"action_taken\":\"HR counselling scheduled\"}")
chk "T37b acknowledge an escalation" "$R" 200
curl -s -H "$A" "$B/brsf/v2/alerts?month=2027-01" | $PY -c "
import sys,json; d=json.load(sys.stdin)
print('ACK', [a['acknowledged'] for a in d['alerts'] if a['rule']=='counselling'])"

# ------------------------------------------------------------- 23 No Show
NS=$(curl -s -H "$A" "$B/brsf/v2/no-show?month=2026-11")
echo "$NS" | $PY -c "import sys,json;d=json.load(sys.stdin);print('NOSHOW rows',d['total'],'pending',d['pending'])"
SCORE_BEFORE=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$SR001?month=2026-11" | $PY -c 'import sys,json;print(json.load(sys.stdin)["score"])')
R=$(curl -s -o /tmp/ns.json -w '%{http_code}' -X POST "$B/brsf/v2/no-show/verify" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"employee_id\":\"$SR001\",\"date\":\"2026-11-12\",\"decision\":\"unreachable\",\"note\":\"Unreachable all day\"}")
chk "T23a verified No Show recorded" "$R" 200
SCORE_AFTER=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$SR001?month=2026-11" | $PY -c 'import sys,json;print(json.load(sys.stdin)["score"])')
chk "T23b verified No Show costs 3 stars" "$((SCORE_BEFORE-SCORE_AFTER))" 3
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/no-show/verify" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"employee_id\":\"$SR001\",\"date\":\"2026-11-12\",\"decision\":\"unreachable\"}")
chk "T23c duplicate No Show verification rejected" "$R" 400
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/no-show/verify" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"employee_id\":\"$SR001\",\"date\":\"2026-11-13\",\"decision\":\"reachable\",\"note\":\"Reached on call\"}")
chk "T23d cleared No Show applies no deduction" "$R" 200
SCORE_CLEAR=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$SR001?month=2026-11" | $PY -c 'import sys,json;print(json.load(sys.stdin)["score"])')
chk "T23e cleared decision leaves the score unchanged" "$SCORE_CLEAR" "$SCORE_AFTER"

# ------------------------------------------- 38-41 employee visibility / privacy
R=$(curl -s -o /dev/null -w '%{http_code}' "$B/brsf/v2/awards?month=2026-11")
chk "T38a anonymous award access blocked" "$R" 403
R=$(curl -s -o /dev/null -w '%{http_code}' -H "$EA" "$B/brsf/v2/variable-pay?month=2026-11")
chk "T38b employee cannot read admin variable pay" "$R" 403
R=$(curl -s -o /dev/null -w '%{http_code}' -H "$EA" "$B/brsf/v2/awards?month=2026-11")
chk "T38c employee cannot read award approvals" "$R" 403
curl -s -X PUT "$B/settings/module-visibility/star_reward" -H "$A" -H 'Content-Type: application/json' \
   -d '{"enabled":false}' -o /dev/null
R=$(curl -s -o /dev/null -w '%{http_code}' -H "$EA" "$B/employee/star-rewards/v2?month=2026-11")
chk "T39 employee V2 view blocked while the module is disabled" "$R" 403
curl -s -X PUT "$B/settings/module-visibility/star_reward" -H "$A" -H 'Content-Type: application/json' \
   -d '{"enabled":true}' -o /dev/null
EV=$(curl -s -H "$EA" "$B/employee/star-rewards/v2?month=2026-11")
echo "$EV" | $PY -c "
import sys,json; d=json.load(sys.stdin)
money=[k for k in ('money','eligible_gross','cap','reward_amount','learning_share','attendance_share') if k in d]
print('EMP_VIEW score', d.get('score'), 'recognition', d.get('recognition',{}).get('individual_recognition'))
print('EMP_MONEY_KEYS', money)"
chk "T40 employee V2 view available once enabled" "$(curl -s -o /dev/null -w '%{http_code}' -H "$EA" "$B/employee/star-rewards/v2?month=2026-11")" 200
R=$(curl -s -o /dev/null -w '%{http_code}' -H "$EA" "$B/brsf/v2/variable-pay/export/xlsx?month=2026-11")
chk "T41 employee cannot export variable pay" "$R" 403
curl -s -X PUT "$B/settings/module-visibility/star_reward" -H "$A" -H 'Content-Type: application/json' \
   -d '{"enabled":false}' -o /dev/null
chk "T39b visibility restored to disabled" \
    "$(curl -s -o /dev/null -w '%{http_code}' -H "$EA" "$B/employee/star-rewards/v2?month=2026-11")" 403

# -------------------------------------------------- 42-44 historical workflow
PV=$(curl -s -H "$A" "$B/brsf/v2/historical-preview?month=2026-11")
TOKEN=$(echo "$PV" | $PY -c 'import sys,json;print(json.load(sys.stdin)["preview_token"])')
echo "$PV" | $PY -c "import sys,json;d=json.load(sys.stdin);print('PREVIEW counts',d['counts'],'read_only',d['read_only'])"
chk "T42 preview returns a confirmation token" "$([ ${#TOKEN} -gt 10 ] && echo yes)" yes
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/historical/apply" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"preview_token\":\"$TOKEN\"}")
chk "T43a apply without explicit confirmation rejected" "$R" 400
LINES_BEFORE=$(mongosh --quiet "$(grep '^MONGO_URL' /app/backend/.env | cut -d'"' -f2)/$(grep '^DB_NAME' /app/backend/.env | cut -d'"' -f2)" --eval 'db.brsf_star_lines.countDocuments({})')
R=$(curl -s -o /tmp/ha.json -w '%{http_code}' -X POST "$B/brsf/v2/historical/apply" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"preview_token\":\"$TOKEN\",\"confirm\":true}")
chk "T43b authorized historical confirmation accepted" "$R" 200
cat /tmp/ha.json | $PY -c "import sys,json;d=json.load(sys.stdin);print('APPLIED',d['applied'],'generated',d['generated_star_lines'],'stale',len(d['stale']))"
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/historical/apply" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"preview_token\":\"$TOKEN\",\"confirm\":true}")
chk "T43c a consumed preview token cannot be replayed" "$R" 400

# ------------------------------------------- 45-48 finalization + protection
R=$(curl -s -o /tmp/mon.json -w '%{http_code}' -X POST "$B/brsf/v2/monetary/approve" -H "$A" -H 'Content-Type: application/json' \
   -d '{"month":"2026-11"}')
chk "T46 monetary approval blocked while a salary is missing" "$R" 400
cat /tmp/mon.json
SR003=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2026-11&search=Pending" | $PY -c 'import sys,json;print(json.load(sys.stdin)["rows"][0]["employee_id"])')
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/salaries" -H "$A" -H 'Content-Type: application/json' \
  -d "{\"employee_id\":\"$SR003\",\"effective_month\":\"2026-11\",\"gross_salary\":40000}")
chk "T46a missing salary configured before finalization" "$R" 200
# every remaining employee without an applicable salary must be configured first
for CODE in FEB0 FEB1 FEB2 NOLINE; do
  EMP=$(curl -s -H "$A" "$B/brsf/v2/variable-pay?month=2026-11&search=$CODE" | $PY -c 'import sys,json;r=json.load(sys.stdin)["rows"];print(r[0]["employee_id"] if r else "")')
  [ -n "$EMP" ] && curl -s -o /dev/null -X POST "$B/brsf/v2/salaries" -H "$A" -H 'Content-Type: application/json' \
     -d "{\"employee_id\":\"$EMP\",\"effective_month\":\"2026-11\",\"gross_salary\":40000}"
done

FIN=$(curl -s -X POST "$B/brsf/finalize" -H "$A" -H 'Content-Type: application/json' -d '{"month":"2026-11","note":"phase2 test"}')
echo "$FIN" | $PY -c "import sys,json;d=json.load(sys.stdin);print('FINALIZE',d.get('v2_snapshot'))"
SNAP_SCORE=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$SR001?month=2026-11" | $PY -c 'import sys,json;print(json.load(sys.stdin)["score"])')
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/salaries" -H "$A" -H 'Content-Type: application/json' \
  -d "{\"employee_id\":\"$SR001\",\"effective_month\":\"2026-11\",\"gross_salary\":90000}")
chk "T48a finalized month protects the salary record" "$R" 400
# simulate an out-of-band source change (salary increment) on a finalized month
$PY - <<'PYX'
import os, pymongo
from dotenv import load_dotenv
load_dotenv('/app/backend/.env')
db = pymongo.MongoClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
emp = db.employees.find_one({"custom_employee_id": "SR001"}, {"_id": 0, "id": 1})
db.brsf_employee_salaries.update_one({"employee_id": emp["id"], "effective_month": "2026-10"},
                                     {"$set": {"gross_salary": 90000}})
print("source salary changed to 90000")
PYX
AFTER=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$SR001?month=2026-11" | $PY -c 'import sys,json;d=json.load(sys.stdin);print(d["money"]["eligible_gross"],d["score"],d.get("from_snapshot"))')
echo "AFTER_SALARY_CHANGE $AFTER"
chk "T47 a salary increase cannot change a finalized result" "$AFTER" "55000 $SNAP_SCORE True"
R=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$B/brsf/v2/no-show/verify" -H "$A" -H 'Content-Type: application/json' \
   -d "{\"month\":\"2026-11\",\"employee_id\":\"$SR001\",\"date\":\"2026-11-20\",\"decision\":\"unreachable\"}")
chk "T45 a finalized month rejects new findings" "$R" 400
R=$(curl -s -o /tmp/ma.json -w '%{http_code}' -X POST "$B/brsf/v2/monetary/approve" -H "$A" -H 'Content-Type: application/json' -d '{"month":"2026-11"}')
chk "T46b monetary approval succeeds once every salary is configured" "$R" 200
cat /tmp/ma.json | $PY -c "import sys,json;d=json.load(sys.stdin);print('MONETARY',d['employees'],d['total_reward'])"
curl -s -X POST "$B/brsf/reopen" -H "$A" -H 'Content-Type: application/json' \
  -d '{"month":"2026-11","reason":"phase2 regression test"}' -o /dev/null
REOPEN=$(curl -s -H "$A" "$B/brsf/v2/variable-pay/$SR001?month=2026-11" | $PY -c 'import sys,json;d=json.load(sys.stdin);print(d["money"]["eligible_gross"],d.get("from_snapshot"))')
echo "AFTER_REOPEN $REOPEN"
chk "T45b reopening releases the snapshot" "$REOPEN" "90000 None"

# ------------------------------------------------------------- V1 protection
LINES_AFTER=$(mongosh --quiet "$(grep '^MONGO_URL' /app/backend/.env | cut -d'"' -f2)/$(grep '^DB_NAME' /app/backend/.env | cut -d'"' -f2)" --eval 'db.brsf_star_lines.countDocuments({})')
echo "STAR_LINES before=$LINES_BEFORE after=$LINES_AFTER"
R=$(curl -s -o /dev/null -w '%{http_code}' -H "$A" "$B/brsf/v2/variable-pay?month=2026-09")
chk "T02 September 2026 stays on V1 for variable pay" "$R" 400

echo "---- phase2: $pass passed, $fail failed"
