#!/usr/bin/env bash
# Isolated-DB test driver for Settings → API Key Management + automation APIs
set -u
B=http://localhost:8001
jqp() { python3 -c "import sys,json;d=json.load(sys.stdin);print(json.dumps(d)[:600])"; }

TOKEN=$(curl -s -X POST $B/api/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"HrAdmin@2109"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['token'])")
echo "admin token: ${TOKEN:0:12}…"

create_key() {
  curl -s -X POST $B/api/settings/api-keys -H "Authorization: Bearer $TOKEN" \
    -H 'Content-Type: application/json' \
    -d "{\"name\":\"$1\",\"description\":\"test\",\"operation\":\"$2\"}"
}
echo "--- create keys"
CK=$(create_key "GSheet Create" "employee.create")
DK=$(create_key "GSheet Deactivate" "employee.deactivate")
CKEY=$(echo "$CK" | python3 -c "import sys,json;print(json.load(sys.stdin)['api_key'])")
CKID=$(echo "$CK" | python3 -c "import sys,json;print(json.load(sys.stdin)['key']['id'])")
DKEY=$(echo "$DK" | python3 -c "import sys,json;print(json.load(sys.stdin)['api_key'])")
DKID=$(echo "$DK" | python3 -c "import sys,json;print(json.load(sys.stdin)['key']['id'])")
echo "create key: ${CKEY:0:20}… / deactivate key: ${DKEY:0:20}…"
echo "$CK" | python3 -c "import sys,json;d=json.load(sys.stdin);print('docs op:',d['documentation']['operation'],'| url:',d['documentation']['api_url'])"
echo "$DK" | python3 -c "import sys,json;d=json.load(sys.stdin);print('docs op:',d['documentation']['operation'])"

call() { # $1=key $2=path $3=json
  curl -s -o /tmp/resp.json -w "%{http_code}" -X POST "$B/api/automation/employees/$2" \
    -H "Authorization: Bearer $1" -H 'Content-Type: application/json' -d "$3"
}
show() { echo "  HTTP $1 -> $(head -c 500 /tmp/resp.json)"; }

echo "--- T1 wrong operation (create key -> deactivate endpoint)"
C=$(call "$CKEY" deactivate '{"request_id":"T1","employee_id":"BB902","action":"deactivate","inactive_type":"Relieved","relieving_date":"2026-12-23"}'); show $C
echo "--- T2 wrong operation (deactivate key -> create endpoint)"
C=$(call "$DKEY" create '{"request_id":"T2","employee":{"full_name":"X"}}'); show $C
echo "--- T3 invalid key"
C=$(call "bbk_deadbeef.nope" create '{"request_id":"T3"}'); show $C
echo "--- T4 no auth header"
C=$(curl -s -o /tmp/resp.json -w "%{http_code}" -X POST "$B/api/automation/employees/create" -H 'Content-Type: application/json' -d '{}'); show $C

echo "--- T5 validation error (missing fields)"
C=$(call "$CKEY" create '{"request_id":"T5","employee":{"full_name":"Partial Guy","official_email":"partial@example.com"}}'); show $C
echo "--- T6 invalid department/team"
C=$(call "$CKEY" create '{"request_id":"T6","employee":{"employee_id":"BB950","name":"Bad Dept","official_email":"bad.dept@example.com","department":"No Such Dept","team":"Nope","designation":"Research Associate","joining_date":"2027-01-05","office_location":"Chennai"}}'); show $C
echo "--- T7 department/team mismatch"
C=$(call "$CKEY" create '{"request_id":"T7","employee":{"employee_id":"BB951","name":"Mismatch","official_email":"mismatch@example.com","department":"Research Unit","team":"Facilities","designation":"Research Associate","joining_date":"2027-01-05","office_location":"Chennai"}}'); show $C

echo "--- T8 valid create"
PAY='{"request_id":"GS-CREATE-000101","employee":{"employee_id":"BB101","name":"Arun Kumar","official_email":"arun.test@example.com","phone":"9876543210","department":"Research Unit","team":"Framework - Parallelism","designation":"Research Associate","employment_type":"Full-Time","joining_date":"2027-01-05","office_location":"Chennai"}}'
C=$(call "$CKEY" create "$PAY"); show $C
echo "--- T9 idempotent retry (same payload)"
C=$(call "$CKEY" create "$PAY"); show $C
echo "--- T10 same request_id different payload -> 409"
C=$(call "$CKEY" create '{"request_id":"GS-CREATE-000101","employee":{"employee_id":"BB102"}}'); show $C
echo "--- T11 duplicate email, new request_id -> 409 already exists"
C=$(call "$CKEY" create '{"request_id":"GS-CREATE-000102","employee":{"employee_id":"BB101","name":"Arun Kumar","official_email":"arun.test@example.com","department":"Research Unit","team":"Framework - Parallelism","designation":"Research Associate","joining_date":"2027-01-05","office_location":"Chennai"}}'); show $C
echo "--- T12 email belongs to different employee id -> conflict"
C=$(call "$CKEY" create '{"request_id":"GS-CREATE-000103","employee":{"employee_id":"BB999","name":"Clash","official_email":"existing.active@example.com","department":"Research Unit","team":"Framework - Parallelism","designation":"Research Associate","joining_date":"2027-01-05","office_location":"Chennai"}}'); show $C
echo "--- T13 inactive employee email -> denied"
C=$(call "$CKEY" create '{"request_id":"GS-CREATE-000104","employee":{"employee_id":"BB901","name":"Already Relieved","official_email":"relieved.one@example.com","department":"Research Unit","team":"Framework - Parallelism","designation":"Research Associate","joining_date":"2027-01-05","office_location":"Chennai"}}'); show $C
echo "--- T14 duplicate employee id -> rejected"
C=$(call "$CKEY" create '{"request_id":"GS-CREATE-000105","employee":{"employee_id":"BB101","name":"Dup Id","official_email":"dup.id@example.com","department":"Research Unit","team":"Framework - Parallelism","designation":"Research Associate","joining_date":"2027-01-05","office_location":"Chennai"}}'); show $C

echo "--- T15 reissue for active employee"
C=$(call "$CKEY" create '{"request_id":"GS-REISSUE-000101","action":"reissue_credentials","employee_id":"BB900","official_email":"existing.active@example.com"}'); show $C
echo "--- T16 reissue retry (idempotent, no new password)"
C=$(call "$CKEY" create '{"request_id":"GS-REISSUE-000101","action":"reissue_credentials","employee_id":"BB900","official_email":"existing.active@example.com"}'); show $C
echo "--- T17 reissue for inactive employee -> denied"
C=$(call "$CKEY" create '{"request_id":"GS-REISSUE-000102","action":"reissue_credentials","employee_id":"BB901","official_email":"relieved.one@example.com"}'); show $C
echo "--- T18 reissue email mismatch -> conflict"
C=$(call "$CKEY" create '{"request_id":"GS-REISSUE-000103","action":"reissue_credentials","employee_id":"BB900","official_email":"wrong@example.com"}'); show $C

echo "--- T19 deactivate validation error"
C=$(call "$DKEY" deactivate '{"request_id":"GS-DEACT-1","employee_id":"BB902"}'); show $C
echo "--- T20 deactivate unknown employee"
C=$(call "$DKEY" deactivate '{"request_id":"GS-DEACT-2","employee_id":"BB404","action":"deactivate","inactive_type":"Relieved","relieving_date":"2026-12-23"}'); show $C
echo "--- T21 deactivate valid"
DP='{"request_id":"GS-DEACTIVATE-000092","employee_id":"BB902","action":"deactivate","inactive_type":"Relieved","relieving_date":"2026-12-23","reason":"Employee relieved from organization"}'
C=$(call "$DKEY" deactivate "$DP"); show $C
echo "--- T22 deactivate retry (idempotent)"
C=$(call "$DKEY" deactivate "$DP"); show $C
echo "--- T23 deactivate already-inactive (new request id)"
C=$(call "$DKEY" deactivate '{"request_id":"GS-DEACT-3","employee_id":"BB902","action":"deactivate","inactive_type":"Terminated","relieving_date":"2026-12-24"}'); show $C

echo "--- T24 disable key then call"
curl -s -X POST $B/api/settings/api-keys/$DKID/disable -H "Authorization: Bearer $TOKEN" >/dev/null
C=$(call "$DKEY" deactivate '{"request_id":"GS-DEACT-4","employee_id":"BB900","action":"deactivate","inactive_type":"Relieved","relieving_date":"2026-12-23"}'); show $C
echo "--- T25 reactivate then rotate"
curl -s -X POST $B/api/settings/api-keys/$DKID/reactivate -H "Authorization: Bearer $TOKEN" | jqp
ROT=$(curl -s -X POST $B/api/settings/api-keys/$DKID/rotate -H "Authorization: Bearer $TOKEN")
NEWKEY=$(echo "$ROT" | python3 -c "import sys,json;print(json.load(sys.stdin)['api_key'])")
echo "  old key after rotate:"
C=$(call "$DKEY" deactivate '{"request_id":"GS-DEACT-5","employee_id":"BB900","action":"deactivate","inactive_type":"Relieved","relieving_date":"2026-12-23"}'); show $C
echo "  new key (validation check only):"
C=$(call "$NEWKEY" deactivate '{"request_id":"GS-DEACT-6","employee_id":"BB900"}'); show $C
echo "--- T26 revoke then call"
curl -s -X POST $B/api/settings/api-keys/$DKID/revoke -H "Authorization: Bearer $TOKEN" >/dev/null
C=$(call "$NEWKEY" deactivate '{"request_id":"GS-DEACT-7","employee_id":"BB900","action":"deactivate","inactive_type":"Relieved","relieving_date":"2026-12-23"}'); show $C
echo "  reactivate revoked key (must fail):"
curl -s -X POST $B/api/settings/api-keys/$DKID/reactivate -H "Authorization: Bearer $TOKEN" | jqp

echo "--- T27 edit metadata (operation immutable)"
curl -s -X PUT $B/api/settings/api-keys/$CKID -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"GSheet Create (renamed)","description":"updated","operation":"employee.deactivate"}' | jqp

echo "--- T28 docs + download"
curl -s "$B/api/settings/api-keys/$CKID/documentation" -H "Authorization: Bearer $TOKEN" | python3 -c "import sys,json;d=json.load(sys.stdin);print('openapi paths:',list(d['paths'].keys()),'| secret in docs:', 'secret_hash' in json.dumps(d) or 'bbk_' in json.dumps(d))"
curl -s -D- -o /tmp/docs.json "$B/api/settings/api-keys/$CKID/documentation?download=true" -H "Authorization: Bearer $TOKEN" | grep -i "content-disposition\|cache-control"

echo "--- T29 usage history"
curl -s "$B/api/settings/api-keys/$CKID/usage" -H "Authorization: Bearer $TOKEN" | python3 -c "
import sys,json;d=json.load(sys.stdin);rows=d['usage']
print('rows:',len(rows));
print('leaks:', any('password' in json.dumps(r).lower() or 'bbk_' in json.dumps(r) for r in rows))
for r in rows[:6]: print(' ',r['created_at'][:19], r['requested_operation'], r['result'], r['http_status'], r.get('request_id'), (r.get('failure_reason') or '')[:60])
"
echo "--- T30 non-admin access"
EMP=$(curl -s -X POST $B/api/auth/login -H 'Content-Type: application/json' -d '{"username":"existing.active","password":"old@1234"}' | python3 -c "import sys,json;d=json.load(sys.stdin);print(d.get('token',''))")
echo "  employee token: ${EMP:0:10}…"
curl -s -o /tmp/r2 -w "  employee GET api-keys -> %{http_code}\n" "$B/api/settings/api-keys" -H "Authorization: Bearer $EMP"
head -c 200 /tmp/r2; echo
