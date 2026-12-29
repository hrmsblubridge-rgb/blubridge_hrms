"""ASGI entry point that runs the application with a frozen IST clock.

Test infrastructure only: some Paid Leave acceptance cases (next-month advance
reservation, then settlement at the start of that month) can only be exercised from two
different "today" values. Start it with, for example:

    FROZEN_IST=2026-10-24 DB_NAME=test_database MONGO_URL=... \
        python -m uvicorn tests.frozen_runtime:app --port 8098

It patches the clock helpers only; no application logic is changed.
"""
import os
from datetime import datetime

from zoneinfo import ZoneInfo

import server
import paid_leave_v2

IST = ZoneInfo("Asia/Kolkata")
_frozen = os.environ.get("FROZEN_IST")

if _frozen:
    parts = [int(p) for p in _frozen.replace("T", "-").replace(":", "-").split("-")]
    parts += [0] * (6 - len(parts))
    FROZEN = datetime(*parts[:6], tzinfo=IST)  # type: ignore[arg-type]

    def _frozen_now():
        return FROZEN

    server.get_ist_now = _frozen_now
    # paid_leave_v2 reads the clock through its injected dependency map.
    if isinstance(getattr(paid_leave_v2, "D", None), dict):
        paid_leave_v2.D["get_ist_now"] = _frozen_now
    print(f"[frozen_runtime] clock frozen at {FROZEN.isoformat()}")

app = server.app
