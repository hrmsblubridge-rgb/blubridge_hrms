# Helper: inspect/reset policy-ack state for TESTPA UI employees only (local test_database)
import os, sys
from pymongo import MongoClient
from dotenv import load_dotenv
load_dotenv('/app/backend/.env')
db = MongoClient(os.environ['MONGO_URL'])[os.environ['DB_NAME']]
EMPS = ['TESTPA_UI_emp', 'TESTPA_UI_emp2']
cmd = sys.argv[1] if len(sys.argv) > 1 else 'show'
if cmd == 'reset':
    print('acks deleted', db.policy_ack_records.delete_many({'employee_id': {'$in': EMPS}}).deleted_count)
    print('views deleted', db.policy_views.delete_many({'employee_id': {'$in': EMPS}}).deleted_count)
print('users', list(db.users.find({'username': {'$in': ['testpa_ui_emp', 'testpa_ui_emp2']}}, {'_id': 0, 'username': 1, 'employee_id': 1, 'role': 1})))
print('acks', list(db.policy_ack_records.find({'employee_id': {'$in': EMPS}}, {'_id': 0, 'employee_id': 1, 'policy_id': 1, 'policy_version': 1})))
print('views', db.policy_views.count_documents({'employee_id': {'$in': EMPS}}))
for p in db.policies.find({'id': {'$in': ['policy_leave', 'policy_it', 'policy_admin_induction']}}, {'_id': 0, 'id': 1, 'version': 1, 'current_version_id': 1, 'withdrawn': 1}):
    print('policy', p)
for v in db.policy_versions.find({'policy_id': 'policy_it'}, {'_id': 0, 'id': 1, 'version': 1, 'status': 1}):
    print('  it-version', v)
