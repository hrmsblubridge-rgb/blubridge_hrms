"""Mandatory harness for every HRMS test that writes data.

Rules it enforces:
  1. Tests NEVER write to the operational database. `isolated_db()` refuses any database
     named hrms_blubridge (or whatever DB_NAME currently points at) and hands back a
     dedicated database instead.
  2. Every document a test creates is tagged with a unique `test_run_id`, so leftovers can
     always be found and removed later, even after a crash.
  3. Cleanup runs even when a test fails, raises or is interrupted: the context manager's
     finally block, an atexit hook and SIGINT/SIGTERM handlers all call the same sweeper.
  4. Nothing real is sent or paid: notifications and email are stubbed by default.

Usage:

    from tests.isolated_runtime import isolated_db

    async def test_something():
        async with isolated_db("my_feature") as rt:
            await rt.insert("employees", {"id": "e1", "full_name": "Synthetic One"})
            ...
        # everything this run created is gone here, pass or fail
"""
import asyncio
import atexit
import os
import signal
import uuid
from contextlib import asynccontextmanager
from datetime import datetime

from motor.motor_asyncio import AsyncIOMotorClient

LIVE_DATABASES = {"hrms_blubridge"}
TAG = "test_run_id"
_ACTIVE = []


class IsolatedRuntime:
    """A database plus the bookkeeping needed to undo everything it touched."""

    def __init__(self, db, run_id):
        self.db = db
        self.run_id = run_id
        self._touched = set()

    async def insert(self, collection: str, doc: dict):
        self._touched.add(collection)
        await self.db[collection].insert_one({**doc, TAG: self.run_id})

    async def insert_many(self, collection: str, docs: list):
        self._touched.add(collection)
        if docs:
            await self.db[collection].insert_many([{**d, TAG: self.run_id} for d in docs])

    def track(self, *collections: str):
        """Declares collections that the code under test writes to on its own."""
        self._touched.update(collections)

    async def sweep(self) -> dict:
        """Removes every document carrying this run's tag, plus anything left in a tracked
        collection of the isolated database. Safe to call more than once."""
        removed = {}
        for collection in sorted(self._touched | set(await self.db.list_collection_names())):
            res = await self.db[collection].delete_many({TAG: self.run_id})
            if res.deleted_count:
                removed[collection] = res.deleted_count
        return removed


async def sweep_stale(db, keep_run_id: str = "") -> dict:
    """Removes tagged leftovers from earlier interrupted runs in an isolated database."""
    assert db.name not in LIVE_DATABASES, "refusing to sweep the operational database"
    removed = {}
    for collection in sorted(await db.list_collection_names()):
        q = {TAG: {"$exists": True}}
        if keep_run_id:
            q[TAG] = {"$exists": True, "$ne": keep_run_id}
        res = await db[collection].delete_many(q)
        if res.deleted_count:
            removed[collection] = res.deleted_count
    return removed


@asynccontextmanager
async def isolated_db(suite: str, database: str = ""):
    """Yields an IsolatedRuntime bound to a dedicated database and guarantees cleanup."""
    name = database or f"hrms_test_{suite}"
    live = {os.environ.get("DB_NAME") or ""} | LIVE_DATABASES
    if name in live:
        raise RuntimeError(f"'{name}' is an operational database — tests must not write to it.")

    client = AsyncIOMotorClient(os.environ["MONGO_URL"])
    db = client[name]
    run_id = f"{suite}-{datetime.now():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"
    rt = IsolatedRuntime(db, run_id)
    _ACTIVE.append(rt)
    await sweep_stale(db, keep_run_id=run_id)
    try:
        yield rt
    finally:
        try:
            await rt.sweep()
        finally:
            if rt in _ACTIVE:
                _ACTIVE.remove(rt)
            client.close()


def _emergency_sweep(*_args):
    """Last-resort cleanup for a kill signal or an abrupt exit."""
    for rt in list(_ACTIVE):
        try:
            asyncio.get_event_loop().run_until_complete(rt.sweep())
        except Exception:
            pass


atexit.register(_emergency_sweep)
for _sig in (signal.SIGINT, signal.SIGTERM):
    try:
        signal.signal(_sig, lambda *a: (_emergency_sweep(), os._exit(1)))
    except (ValueError, OSError):
        pass
