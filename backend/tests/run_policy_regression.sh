#!/bin/bash
cd /app/backend
export REACT_APP_BACKEND_URL=$(grep REACT_APP_BACKEND_URL /app/frontend/.env | cut -d= -f2)
python3 -c "
import os
from dotenv import load_dotenv; load_dotenv('/app/backend/.env')
assert 'localhost' in os.environ['MONGO_URL'] and os.environ['DB_NAME']=='test_database'" || exit 1
run() {
  PAREG_USER_PWD=$3 python3 tests/fixtures_policy_regression.py seed "$2" ack >/dev/null
  r=$(timeout 200 python3 -m pytest tests/$1 -q -p no:cacheprovider -rfEs 2>&1)
  echo "$1: $(echo "$r" | tail -1)"
  echo "$r" | grep -E "^(FAILED|ERROR|SKIPPED)" | cut -c1-230 | sed "s/^/   /"
  python3 tests/fixtures_policy_regression.py clean >/dev/null
}
run test_policy_applicability.py HrAdmin@2109 pass123
run test_policy_visibility.py pass123 pass123
run test_policies_education_experience.py admin pass123
run test_rbac_isolation.py 'HrAdmin786$' pass123
run test_rbac_notifications.py pass123 user
run test_auth_session_security.py 'HrAdmin786$' pass123
run test_asset_requests.py pass123 pass123
run test_policy_ack_enforcement.py pass123 pass123
