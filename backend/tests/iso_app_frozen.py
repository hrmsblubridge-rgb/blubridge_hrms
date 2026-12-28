"""Isolated test harness app: the real FastAPI app with a FROZEN IST clock.

Used only to run date-bound API suites (which assume a specific business date) against
the isolated runtime/database. Never used by the production or preview service.

  FROZEN_IST=2026-10-24T10:00 MONGO_URL=mongodb://localhost:27017 DB_NAME=test_database \
      python -m uvicorn tests.iso_app_frozen:app --port 8002
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, '/app/backend')

import server  # noqa: E402
import paid_leave_v2  # noqa: E402

FROZEN = os.environ.get("FROZEN_IST")
if FROZEN:
    fixed = datetime.fromisoformat(FROZEN).replace(tzinfo=server.IST)

    def _frozen_now():
        return fixed

    server.get_ist_now = _frozen_now
    paid_leave_v2.D["get_ist_now"] = _frozen_now
    for mod in list(sys.modules.values()):
        if getattr(mod, "__name__", "").startswith(("star_reward", "warning_module",
                                                     "settings_module", "it_asset")):
            if hasattr(mod, "get_ist_now"):
                mod.get_ist_now = _frozen_now
    print(f"[iso-harness] frozen IST clock: {fixed.isoformat()}")

app = server.app
