"""Policy lookup failure must not lock employees out, and must not be read as 'all acknowledged'."""
import asyncio
import sys

sys.path.insert(0, '/app/backend')
import policy_compliance as pc  # noqa: E402


class _Boom:
    def __getattr__(self, name):
        raise RuntimeError("simulated database failure")


async def main():
    audit = []

    async def _audit(*a, **k):
        audit.append(a)
    pc._deps.update({
        "db": _Boom(),
        "ALL_ADMIN_ROLES": ["hr", "system_admin"],
        "log_audit": _audit,
    })

    class Req:
        method = "GET"

        class url:
            path = "/api/employee/attendance"
        headers = {}

    user = {"id": "u1", "employee_id": "e1", "role": "employee"}
    assert pc.enabled(), "enable POLICY_ACK_ENFORCEMENT_ENABLED=true for this test"
    await pc.enforce(Req(), user)           # must NOT raise -> no lockout
    print("PASS  enforce() fails open on a lookup error (no lockout)")
    assert audit, "failure should be auditable"
    print("PASS  lookup failure is recorded in the audit trail")
    assert "e1" not in pc._clear_cache
    print("PASS  failure is never cached as 'all acknowledged'")

asyncio.run(main())
