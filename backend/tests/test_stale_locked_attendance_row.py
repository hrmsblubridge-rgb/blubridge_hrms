# Regression: stale future-dated "locked" attendance rows must NOT block real
# biometric punches (_is_locked_attendance_row). Legit corrections stay protected.
import os
import pytest
import requests
from pymongo import MongoClient

def _env(path, key):
    for line in open(path):
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"')

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or _env("/app/frontend/.env", "REACT_APP_BACKEND_URL")).rstrip("/")
MONGO_URL = _env("/app/backend/.env", "MONGO_URL")
DB_NAME = _env("/app/backend/.env", "DB_NAME")

EMP = "TEST_STALE_EMP_1"
BIO = "TESTBIO996"
db = MongoClient(MONGO_URL)[DB_NAME]

# date -> seed row (None = no row)
STALE = "2026-09-18T19:47:20.839544+05:30"
SEEDS = {
    "10-11-2026": dict(id="TEST_STALE_ATT_1", check_in="09:15 AM", check_in_24h="09:15", check_out="06:30 PM",
                       check_out_24h="18:30", status="Present", source="missed_punch", missed_punch_corrected=True,
                       missed_punch_corrected_at=STALE, updated_at=STALE, created_at=STALE),
    "09-11-2026": dict(id="TEST_STALE_ATT_2", check_in="09:30 AM", check_in_24h="09:30", check_out="07:00 PM",
                       check_out_24h="19:00", status="Present", source="corrected", missed_punch_corrected=True,
                       missed_punch_corrected_at="2026-11-09T20:00:00+05:30", updated_at="2026-11-09T20:00:00+05:30"),
    "06-11-2026": dict(id="TEST_STALE_ATT_3", check_in="10:00 AM", check_in_24h="10:00", check_out="07:00 PM",
                       check_out_24h="19:00", status="Present", source="manual", is_manual_override=True,
                       updated_at="2026-11-07T11:00:00+05:30", created_at="2026-11-06T10:00:00+05:30"),
    "05-11-2026": dict(id="TEST_STALE_ATT_4", check_in="10:00 AM", check_in_24h="10:00", check_out="07:00 PM",
                       check_out_24h="19:00", status="Present", source="manual", is_manual_override=True,
                       updated_at=STALE, created_at=STALE),
    "02-11-2026": dict(id="TEST_STALE_ATT_5", check_in="10:00 AM", check_in_24h="10:00", check_out="07:00 PM",
                       check_out_24h="19:00", status="Present", source="corrected", is_approved_correction=True,
                       missed_punch_corrected=True, missed_punch_corrected_at="2026-11-02T08:00:00+05:30",
                       created_at=STALE),
    "30-10-2026": dict(id="TEST_STALE_ATT_6", check_in="10:00 AM", check_in_24h="10:00", check_out="07:00 PM",
                       check_out_24h="19:00", status="Present", source="corrected", missed_punch_corrected=True,
                       missed_punch_corrected_at=STALE, updated_at="2026-10-31T09:00:00+05:30"),
    "03-11-2026": dict(id="TEST_STALE_ATT_7", check_in="10:05 AM", check_in_24h="10:05", check_out=None,
                       check_out_24h=None, status="Login", source="biometric"),
}
# punches in UTC (IST-5:30)
PUNCHES = {
    "10-11-2026": ["2026-11-10T06:40:00Z"],                          # 12:10 IST only
    "09-11-2026": ["2026-11-09T06:00:00Z"],                          # 11:30 IST
    "06-11-2026": ["2026-11-06T06:00:00Z", "2026-11-06T12:00:00Z"],
    "05-11-2026": ["2026-11-05T06:00:00Z", "2026-11-05T13:30:00Z"],  # 11:30 - 19:00
    "02-11-2026": ["2026-11-02T06:00:00Z"],
    "30-10-2026": ["2026-10-30T06:00:00Z"],
    "03-11-2026": ["2026-11-03T04:35:00Z", "2026-11-03T13:40:00Z"],  # 10:05 - 19:10
    "04-11-2026": ["2026-11-04T04:25:00Z", "2026-11-04T13:30:00Z"],  # 09:55 - 19:00 (no row)
}


def _seed():
    db.attendance.delete_many({"employee_id": EMP})
    for d, s in SEEDS.items():
        doc = {"employee_id": EMP, "emp_name": "TEST_STALE Rishi", "date": d, "is_lop": False}
        doc.update(s)
        db.attendance.insert_one(doc)


def _row(d):
    return db.attendance.find_one({"employee_id": EMP, "date": d}, {"_id": 0})


@pytest.fixture(scope="module")
def token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": "admin", "password": "HrAdmin@2109"})
    if r.status_code != 200:
        pytest.skip("admin login failed")
    return r.json()["token"]


@pytest.fixture(scope="module")
def imported(token):
    assert db.employees.find_one({"id": EMP, "biometric_id": BIO}), "seed employee missing"
    _seed()
    recs = [{"deviceUserId": BIO, "recordTime": t, "ip": "10.101.0.7"} for ts in PUNCHES.values() for t in ts]
    r = requests.post(f"{BASE_URL}/api/attendance/import-biometric", json=recs,
                      headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    yield r.json()
    db.attendance.delete_many({"employee_id": EMP, "id": {"$regex": "^TEST_STALE_ATT_"}})
    db.attendance.delete_many({"employee_id": EMP, "date": "04-11-2026"})


class TestImportBiometric:
    def test_import_counts(self, imported):
        assert imported["unmapped"] == 0 and imported["processed"] >= 8

    def test_stale_corrected_row_overwritten(self, imported):
        r = _row("10-11-2026")
        assert r["check_in_24h"] == "12:10" and r["check_in"] == "12:10 PM"
        assert r["check_out"] is None and r["check_out_24h"] is None
        assert r["status"] == "Loss of Pay" and r["is_lop"] is True
        assert r["source"] == "biometric"
        assert r["missed_punch_corrected"] is False
        assert r["is_manual_override"] is False and r["is_approved_correction"] is False

    def test_legit_missed_punch_correction_protected(self, imported):
        r = _row("09-11-2026")
        assert r["check_in_24h"] == "09:30" and r["check_out_24h"] == "19:00"
        assert r["status"] == "Present" and r["source"] == "corrected" and r["missed_punch_corrected"] is True

    def test_legit_manual_override_protected(self, imported):
        r = _row("06-11-2026")
        assert r["check_in_24h"] == "10:00" and r["source"] == "manual" and r["is_manual_override"] is True

    def test_stale_manual_override_overwritten(self, imported):
        r = _row("05-11-2026")
        assert r["check_in_24h"] == "11:30" and r["check_out_24h"] == "19:00"
        assert r["source"] == "biometric" and r["is_manual_override"] is False

    def test_same_day_stamp_protected(self, imported):
        r = _row("02-11-2026")
        assert r["check_in_24h"] == "10:00" and r["is_approved_correction"] is True

    def test_mixed_stamps_max_wins_protected(self, imported):
        r = _row("30-10-2026")
        assert r["check_in_24h"] == "10:00" and r["missed_punch_corrected"] is True

    def test_unflagged_existing_row_updated(self, imported):
        r = _row("03-11-2026")
        assert r["check_in_24h"] == "10:05" and r["check_out_24h"] == "19:10"
        assert r["source"] == "biometric" and r["status"] != "Login"

    def test_new_row_upserted(self, imported):
        r = _row("04-11-2026")
        assert r and r["check_in_24h"] == "09:55" and r["check_out_24h"] == "19:00"
        assert r["source"] == "biometric" and isinstance(r.get("id"), str)

    def test_get_attendance_reflects(self, imported, token):
        r = requests.get(f"{BASE_URL}/api/attendance", params={"employee_name": "TEST_STALE Rishi",
                         "from_date": "10-11-2026", "to_date": "10-11-2026"},
                         headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200, r.text
        data = r.json()
        rows = data if isinstance(data, list) else (data.get("records") or data.get("data") or data.get("items") or [])
        mine = [x for x in rows if x.get("employee_id") == EMP and x.get("date") == "10-11-2026"]
        assert len(mine) == 1, f"rows={str(data)[:400]}"
        assert mine[0]["check_in"] == "12:10 PM" and mine[0]["check_out"] in (None, "", "-")
        assert mine[0]["status"] == "Loss of Pay"
        assert "_id" not in mine[0]

    def test_non_hr_forbidden(self):
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": "sysadmin", "password": "pass123"})
        if r.status_code != 200:
            pytest.skip("sysadmin login failed")
        r2 = requests.post(f"{BASE_URL}/api/attendance/import-biometric",
                           json=[{"deviceUserId": BIO, "recordTime": "2026-11-10T06:40:00Z"}],
                           headers={"Authorization": f"Bearer {r.json()['token']}"})
        assert r2.status_code == 403


class TestRecompute:
    def test_recompute_respects_rule(self, imported, token):
        # Re-stale the 10-11 row and corrupt the legit one's view; recompute must fix only the stale one
        db.attendance.update_one({"employee_id": EMP, "date": "10-11-2026"}, {"$set": {
            "check_in": "09:15 AM", "check_in_24h": "09:15", "check_out": "06:30 PM", "check_out_24h": "18:30",
            "status": "Present", "source": "missed_punch", "missed_punch_corrected": True,
            "missed_punch_corrected_at": STALE, "updated_at": STALE, "created_at": STALE}})
        r = requests.post(f"{BASE_URL}/api/attendance/recompute-from-punches",
                          params={"employee_id": EMP, "from_date": "01-10-2026", "to_date": "30-11-2026"},
                          headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200, r.text
        body = r.json()
        print("recompute:", body)
        s = _row("10-11-2026")
        assert s["check_in_24h"] == "12:10" and s["check_out_24h"] is None
        assert s["status"] == "Loss of Pay" and s["missed_punch_corrected"] is False
        assert _row("09-11-2026")["check_in_24h"] == "09:30"
        assert _row("06-11-2026")["check_in_24h"] == "10:00"
        assert _row("02-11-2026")["check_in_24h"] == "10:00"
