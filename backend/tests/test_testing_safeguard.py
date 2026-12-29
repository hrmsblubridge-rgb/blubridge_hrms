"""Proves the permanent testing safeguard actually protects the operational database."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server  # noqa: E402
from server import db  # noqa: E402  (captured at import time, exactly like older fixtures)

LIVE = "hrms_blubridge"


async def test_server_db_is_redirected_away_from_the_live_database():
    assert server.db.name != LIVE
    assert server.db.name.startswith("hrms_test")


async def test_module_level_db_handles_are_redirected_too():
    # Older fixtures used `from server import db`; that handle must be redirected as well,
    # otherwise synthetic employees would land in the operational database again.
    assert db.name == server.db.name != LIVE


async def test_writes_land_in_the_isolated_database_only():
    await db.employees.insert_one({"id": "safeguard-probe", "full_name": "Safeguard Probe",
                                   "test_run_id": os.environ.get("HRMS_TEST_RUN_ID")})
    assert await db.employees.count_documents({"id": "safeguard-probe"}) == 1

    live = server.client[LIVE]
    assert await live.employees.count_documents({"id": "safeguard-probe"}) == 0
    assert await live.employees.count_documents({"full_name": "Safeguard Probe"}) == 0


async def test_every_created_record_carries_the_run_id():
    doc = await db.employees.find_one({"id": "safeguard-probe"})
    assert doc["test_run_id"] == os.environ["HRMS_TEST_RUN_ID"]
