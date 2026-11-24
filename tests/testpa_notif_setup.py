import sys
from datetime import datetime, timezone
from pymongo import MongoClient

db = MongoClient("mongodb://localhost:27017")["test_database"]
u = db.users.find_one({"username": "testpa_ui_emp"}, {"_id": 0, "id": 1, "employee_id": 1, "role": 1})
print("user", u)
print("acks", db.policy_ack_records.count_documents({"employee_id": "TESTPA_UI_emp"}))
print("notifs", list(db.notifications.find({"user_id": u["id"]}, {"_id": 0, "id": 1, "title": 1})))
cmd = sys.argv[1] if len(sys.argv) > 1 else ""
now = datetime.now(timezone.utc).isoformat()
if cmd == "insert":
    db.notifications.delete_many({"id": {"$in": ["TESTPA_UI_notif_2", "TESTPA_UI_notif_other"]}})
    db.notifications.insert_one({"id": "TESTPA_UI_notif_2", "user_id": u["id"], "title": "TESTPA delete check",
                                 "message": "TESTPA", "type": "info", "read": False, "created_at": now})
    db.notifications.insert_one({"id": "TESTPA_UI_notif_other", "user_id": "TESTPA_UI_other_user", "title": "TESTPA other",
                                 "message": "TESTPA", "type": "info", "read": False, "created_at": now})
    print("inserted")
if cmd == "check":
    print("own exists:", db.notifications.count_documents({"id": "TESTPA_UI_notif_2"}))
    print("other exists:", db.notifications.count_documents({"id": "TESTPA_UI_notif_other"}))
if cmd == "cleanup":
    r = db.notifications.delete_many({"id": {"$in": ["TESTPA_UI_notif_2", "TESTPA_UI_notif_other"]}})
    print("deleted", r.deleted_count)
