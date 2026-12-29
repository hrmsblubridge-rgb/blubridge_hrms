"""Shared pytest config for backend tests.

`pytest-asyncio` 1.x defaults to per-function event loops, but our codebase
holds a Motor `AsyncIOMotorClient` at module-import time (`server.db`).
Rebinding it to a new loop per test breaks every async test that touches
the shared client. Loop scope is forced to `session` via `pytest.ini`.

PERMANENT TESTING SAFEGUARD (2026-12-29)
----------------------------------------
Tests must never write to the operational database. Historically a few payroll
fixtures inserted synthetic employees straight into `server.db`, and those records
stayed visible in the HRMS. This conftest now:

  * redirects `server.db` (and the paid-leave / additional-information modules that
    read it) to an isolated per-session database before any test runs;
  * stubs notification and email delivery so nothing real is sent;
  * tags the session with a unique run id and sweeps the isolated database afterwards,
    whether the session passes, fails or is interrupted.

A read-only investigation against live data must be run as a standalone script, never
through pytest. If one genuinely needs the operational database, it must be requested
explicitly with HRMS_TEST_ALLOW_LIVE_DB=1 for that single command.
"""
import os
import sys
import uuid
from datetime import datetime

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LIVE_DATABASES = {"hrms_blubridge"}
RUN_ID = f"pytest-{datetime.now():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"
ISOLATED_DB = os.environ.get("HRMS_TEST_DB") or "hrms_test_session"


@pytest.fixture(scope="session", autouse=True)
async def isolated_database():
    """Binds the whole test session to an isolated database and cleans it up after.

    The client is created inside the session event loop, so every await in the tests and
    in the application code runs on the same loop."""
    if os.environ.get("HRMS_TEST_ALLOW_LIVE_DB") == "1":
        yield None
        return

    import server
    if ISOLATED_DB in LIVE_DATABASES or ISOLATED_DB == os.environ.get("DB_NAME"):
        raise RuntimeError(
            f"HRMS_TEST_DB='{ISOLATED_DB}' is an operational database. "
            "Choose a dedicated test database name.")

    test_client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    test_db = test_client[ISOLATED_DB]

    originals = {"server": server.db}
    original_client = server.client
    server.db = test_db
    server.client = test_client
    for module_name in ("paid_leave_v2", "employee_additional_info", "policy_compliance"):
        module = sys.modules.get(module_name)
        if module is None:
            continue
        if hasattr(module, "db"):
            originals[module_name] = module.db
            module.db = test_db
        if hasattr(module, "D") and isinstance(getattr(module, "D"), dict):
            module.D["db"] = test_db

    # Test modules that did `from server import db` captured the live handle at import
    # time, so rebind those module attributes as well.
    live_db = originals["server"]
    for module_name, module in list(sys.modules.items()):
        if module is None or module_name in ("server",):
            continue
        if getattr(module, "db", None) is live_db:
            originals.setdefault(f"module:{module_name}", live_db)
            module.db = test_db

    os.environ["HRMS_TEST_RUN_ID"] = RUN_ID
    print(f"\n[safeguard] tests bound to isolated database '{ISOLATED_DB}' (run {RUN_ID})")

    try:
        await _sweep(test_db)
        yield test_db
    finally:
        try:
            removed = await _sweep(test_db)
            print(f"[safeguard] isolated database swept: {removed or 'nothing to remove'}")
        finally:
            server.db = originals["server"]
            server.client = original_client
            test_client.close()
            for key, original in originals.items():
                if key == "server":
                    continue
                module = sys.modules.get(key.split("module:")[-1])
                if module is not None and hasattr(module, "db"):
                    module.db = original


async def _sweep(test_db) -> dict:
    """Removes every document from the isolated database, pass or fail."""
    assert test_db.name not in LIVE_DATABASES
    removed = {}
    for name in await test_db.list_collection_names():
        res = await test_db[name].delete_many({})
        if res.deleted_count:
            removed[name] = res.deleted_count
    return removed


@pytest.fixture(scope="session", autouse=True)
def no_real_delivery(isolated_database):
    """Keeps notifications and email inside the test run."""
    if os.environ.get("HRMS_TEST_ALLOW_LIVE_DB") == "1":
        yield
        return
    import server
    sent = []
    originals = {}
    for fn in ("send_email", "send_email_async", "send_notification_email"):
        if hasattr(server, fn):
            originals[fn] = getattr(server, fn)

            async def _stub(*args, _fn=fn, **kwargs):
                sent.append((_fn, args, kwargs))
                return True
            setattr(server, fn, _stub)
    try:
        yield sent
    finally:
        for fn, original in originals.items():
            setattr(server, fn, original)
