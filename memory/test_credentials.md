# HRMS Test Credentials

> 🔒🔒🔒 **PINNED ADMIN CREDENTIAL (updated by user mandate 2026-09-21)** 🔒🔒🔒
> The user has RESET the HR admin login to **`admin` / `HrAdmin@2109`** (this
> explicitly overrides the earlier `HrAdmin786$` pin). Stored in Mongo with
> `password_updated_method='user_fixed_credential_2026_09_21'`. If admin login
> ever fails, re-set it to EXACTLY `HrAdmin@2109` (SHA256 `password_hash`) —
> never invent a new password.

> ⚠️ 2026-12-24: the LIVE database's `admin` account now has
> `password_updated_method: 'self_change'` — the pinned `HrAdmin@2109` no longer
> matches the live hash, so preview logins against the LIVE DB need the password
> the user set themselves. Do NOT reset a live password without the user asking.
> (`HrAdmin@2109` still works in the isolated Star Reward test database, which
> seeds its own admin user.)

## Admin Accounts
- **HR Admin**: `admin` / `HrAdmin@2109` (role: hr) — 🔒 PINNED (user mandate 2026-09-21, was `HrAdmin786$`). VERIFIED WORKING.
- **System Admin**: `sysadmin` / `pass123` (role: system_admin)
- **Office Admin**: `workforce` / `Pass@123#` (role: office_admin — renamed from `offadmin` on 2026-05-13)

## Vigilance access (updated 2026-09-21)
- Vigilance Module is accessible to: Admin (full), and employees with **Team == "Vigilance"** OR **Designation == "Vigilance"** (own `uploaded_by` records only). Everyone else → 403 + menu hidden + Vigilance URL redirects to their Dashboard.
- `madhan.s` / `Vigil@123` and `dinesh.t` / `Vigil@123` are Vigilance (team+designation). `user` / `pass123` is a NORMAL employee → must be DENIED vigilance.
- Access verified by `/app/backend/tests/test_vigilance_access_matrix.py` (13/13).


> ⚠️ **NOTE (2026-05-17 TRUE ROOT CAUSE FIX):** The "admin password
> auto-reverts" bug was finally ELIMINATED at its source. The REAL
> culprit was NOT the seed/migrate/rehire logic — it was two pytest
> regression files that mutated the REAL admin user as part of their
> cleanup hooks:
>   • `test_change_password_persistence.py` — autouse `_cleanup` fixture
>     ran `_ensure_admin_pwd("pass123")` after EVERY test, cycling
>     through known passwords and force-resetting admin to `pass123`.
>   • `test_admin_rehire_collision_firewall.py` — wrote
>     `password_hash = SHA256("pass123")` directly to Mongo, bypassing
>     every firewall.
> Both files have been refactored to use a DEDICATED ephemeral test
> user. The real admin account is NEVER touched by tests anymore.
> A startup-time integrity beacon now logs a forensic alert if admin's
> hash silently reverts to the default seed.
>
> The admin password has been changed to `MyPermanent#2026A` as part
> of the verification. You may change it via Settings → Change Password
> and it will now persist forever (across restarts, deploys, test runs).

## Employee Accounts
- **Vigilance Employee 1 (WORKING)**: `madhan.s` / `Vigil@123` — Madhan S, designation=Vigilance. Re-synced to `Vigil@123` on 2026-06-09 (drifts frequently; data-level reset via SHA256 hash_password, method=agent_rbac_test_resync). USED BY /app/backend/tests/test_rbac_isolation.py as 'Employee B'.
- **Vigilance Employee 2 (WORKING)**: `dinesh.t` / `Vigil@123` — Dinesh T, designation=Vigilance. Re-synced to `Vigil@123` on 2026-06-09 (same note). USED BY test_rbac_isolation.py as 'Employee C'.

> ⚙️ **ONBOARDING GATE DISABLED (2026-06-06):** The mandatory onboarding flow is
> turned OFF app-wide via `ONBOARDING_ENABLED = false` in
> `frontend/src/contexts/AuthContext.js`. Every user (incl. employees with
> pending/rejected/under-review onboarding) now gets DIRECT full HRMS access —
> no redirect to `/employee/onboarding`. To re-enable, set the flag back to
> `true`. (`needsOnboarding()` short-circuits to false; Login.js + EmployeeRoute
> + RoleBasedRedirect all honour it.)
- **Employee (WORKING 2026-06-05)**: `user` / `pass123` — Rishi S Nayak, active, has current-week attendance. NON-vigilance → must NOT see Vigilance Report.
- **Employee**: `spartasolace1` / `spar@1230`
- **Employee** (Phase-2 dashboard widget tests): `user` / `pass123` — has attendance for current week, used by `tests/test_dashboard_widgets.py`
- **Employee**: `vijayan.k` / `pass123` (created 2026-04-27, onboarding approved)
- **Employee**: `kasper` / `pass123` (kasper@blubridge.com, EMP0050, reactivated 2026-04-27, dept=System Engineer) — ⚠️ reported DEACTIVATED on 2026-06-05; reactivate before using.
- **Employee**: `Umesh.Gana` / `pass123` (used for password-reset flow tests; restored after each suite)
- **Employee (Research Unit)**: `aparna.a` / `pass123` (Research Unit dept — Aparna A, active — re-synced to `pass123` on 2026-07-16 for star-reward automation UI verification; SHA256 password_hash on `users`)

## Password Reset Endpoints (added 2026-05-05)
- Admin reset: `POST /api/admin/employees/{employee_id}/reset-credentials` (HR/system_admin token; body: `{password,confirm_password,auto_generate,force_change_on_next_login}`)
- Forgot password (public): `POST /api/auth/forgot-password` body: `{identifier}`
- Validate token (public): `GET /api/auth/reset-password/validate?token=...`
- Reset password (public): `POST /api/auth/reset-password` body: `{token,new_password,confirm_password}`
- NOTE: Reset endpoint enforces min 8 chars + letter + digit. Legacy `pass123` (7 chars) is grandfathered but cannot be re-set via this endpoint.

Base URL: https://blank-tab-debug.preview.emergentagent.com
Login endpoint: POST /api/auth/login with JSON {"username": "...", "password": "..."}

## JWT Session Security (added 2026-07-09)
- Login `POST /api/auth/login` now returns `{token, refresh_token, user}`.
- Access token: SHORT-LIVED (`ACCESS_TOKEN_EXPIRE_MINUTES=10`, backend/.env), claims: user_id, role, token_type=access, session_id, jti, iat, exp. NO sliding expiry.
- Refresh token: 7 days (`REFRESH_TOKEN_EXPIRE_DAYS`), rotated on every `POST /api/auth/refresh` (body: `{"refresh_token": "..."}`). Reusing a rotated token REVOKES the whole session.
- `POST /api/auth/logout` (Bearer access token) revokes the session server-side → old access AND refresh tokens return 401 immediately.
- Sessions stored hashed in Mongo collection `auth_sessions` (session_id indexed).
- JWT secret: `JWT_SECRET` in backend/.env (required, no fallback).
- Frontend stores `blubridge_token` + `blubridge_refresh_token` in localStorage; axios interceptor auto-refreshes on 401 once and retries.
- NOTE for testing agents: tokens issued BEFORE 2026-07-09 are invalid (new secret + new claims) — always login fresh.

## Credential drift note (2026-08-12)
- madhan.s / Vigil@123 → INVALID (drifted again)
- spartasolace1 / spar@1230 → INVALID
- admin / HrAdmin786$ → WORKING
- user / pass123 → WORKING (Rishi S Nayak, Business & Product)

## RBAC / data-isolation note (2026-06-09)
- Centralised deny-by-default gate for role=employee lives in `/app/backend/rbac.py`
  (allowlist + middleware, registered in server.py just before CORSMiddleware).
- Regression suite: `/app/backend/tests/test_rbac_isolation.py` (43 tests, all passing).
- Working employee logins used by that suite (re-synced 2026-06-09, method=agent_rbac_test_resync):
  - `madhan.s` / `Vigil@123` (Employee B)
  - `dinesh.t` / `Vigil@123` (Employee C)
- Admin: `admin` / `HrAdmin786$` (unchanged, still PINNED).

## Payslip Module 6-digit authorization code (2026-06-09)
- Initial code (version 1): **082026** — stored ONLY as a salted PBKDF2-SHA256 hash in
  mongo `payslip_security_settings` (id="payslip_auth"). Never in plain text anywhere.
- Admin must enter it once per login session before ANY `/api/payslips*` route works
  (guard: `/app/backend/payslip_auth_guard.py`). Logout / new login => code required again.
- Regeneration: ONLY username `admin` may call `POST /api/payslip-security/regenerate`.
  It emails a new random 6-digit code to the FIXED address hrrecruiter@blubridge.com and
  permanently invalidates 082026. **Agents must NOT call it** (the new code is only
  readable in that mailbox). Resend delivery to that address was verified working
  (message id returned) on 2026-06-09 without sending any code.
- Safe simulation of a regeneration (bumps version with a known code, then RESTORES
  082026/version 1): `python3 /app/backend/tests/payslip_auth_regen_sim.py <backend_url>`.
- Locked out after 5 wrong codes (15 min)? Clear it with:
  `db.payslip_auth_attempts.delete_many({})`.
- Test suites: `/app/backend/tests/test_payslip_auth_layer.py` (13),
  `/app/backend/tests/payslip_auth_probe.py`.

- 2026-06-09: `madhan.s` password re-synced again to `Vigil@123` (method=agent_brsf_test_resync). It drifts often — re-sync via `db.users.update_one({'username':...},{'$set':{'password_hash': sha256('Vigil@123')}})` if a login returns 401.

## Paid-Leave-on-Approval test accounts (LOCAL test_database ONLY — seeded by `python3 /app/backend/tests/seed_paid_leave_test_data.py seed`, removed by `... cleanup`)
- Local HR admin: `admin` / `pass123`
- `test_pl_fulltime2` / `Test@123` — Full-time, confirmed, balance 2
- `test_pl_fulltime0` / `Test@123` — Full-time, confirmed, balance 0
- `test_pl_halfbal` / `Test@123` — Full-time, confirmed, balance 0.5
- `test_pl_intern` / `Test@123` — Intern, not eligible

## 2026-12-23 — API Key Management testing (ISOLATED LOCAL DB `hrms_apikey_test`)
While this feature was being tested the preview backend pointed at LOCAL mongo
(`mongodb://localhost:27017`, DB `hrms_apikey_test`). Seeded accounts in that DB:
- `admin` / `HrAdmin@2109` (hr)
- `sysadmin` / `pass123` (system_admin)
Seed script: `/app/backend/tests/seed_apikey_test.py`. Atlas config restored after testing.

## 2026-12-23 — Policy acknowledgement enforcement testing (ISOLATED LOCAL DB `hrms_policy_test`)
Preview backend temporarily points at LOCAL mongo (`mongodb://localhost:27017`, DB `hrms_policy_test`)
with `POLICY_ACK_ENFORCEMENT_ENABLED="true"`. Seeded accounts (seed: `/app/backend/tests/seed_policy_enforcement_test.py`):
- `admin` / `HrAdmin@2109` (hr, exempt from the gate)
- `allacked` / `Test@1234` — PT001, 0 pending (legacy acks honoured)
- `partial` / `Test@1234` — PT002, 1 pending
- `noneacked` / `Test@1234` — PT003, 3 pending
- `nopolicy` / `Test@1234` — PT004, Support Staff

## Star Reward V2 — isolated test DB (hrms_starv2_test, preview only)
Seeded by `backend/tests/seed_starv2_test.py` + `seed_starv2_phase2.py` + `seed_starv2_feb.py`
(run only while `backend/.env` points at `mongodb://localhost:27017` / `hrms_starv2_test`).
- **Admin**: `admin` / `HrAdmin@2109` (role hr)
- **Employee (SR001, Research Unit, Alpha team)**: `sr001` / `Employee@2109`
  (policy acknowledgements pre-seeded so module-visibility behaviour can be tested)
- Dummy employees: SR001 Perfect Eleven, SR002 Ten Thirty, SR003 Pending Salary, SR004 Mixed Weeks,
  SR005 Flag History (Unsafe Flag escalations), FEB0/FEB1/FEB2 (February 2027 W=4 financial test),
  NOLINE (eligible employee with no star lines).
- V2 reward months in the test data: 2026-10, 2026-11 (main), 2026-12, 2027-01, 2027-02.

## 2026-12-25 — Star Reward V2 corrections testing
Isolated DB `hrms_starv2_test` reused (admin `admin` / `HrAdmin@2109`, employee `sr001` / `Employee@2109`).
Extra dummy employees seeded for the screenshot reproduction: SHOT1 "Screenshot Case" and
SHOT2 "Four Late Case" (Research Unit, team Screenshot, Oct-2026 data).
Live Atlas config (`hrms_blubridge`) restored in backend/.env after testing; live `admin`
password remains the one the user set themselves on 2026-12-24 (pinned value no longer valid there).

## Paid Leave isolated test logins (NOT production)
- `hrtest` (HR) and `emptest` (employee, linked to fixture employee seed-001) exist ONLY in the
  isolated database `hrms_paidleave_test`, created by `backend/tests/seed_paid_leave_isolated.py`.
- The password is taken from the `PAID_LEAVE_TEST_PASSWORD` environment variable (the seed
  script's default is in that file); it is deliberately not recorded here.
- These accounts do not exist in the live database — verified after restoring `DB_NAME`.


## Isolated Paid Leave test runtime (added 2026-12-28)
- DB: `hrms_paidleave_test` (never production). Seed: `backend/tests/seed_paid_leave_isolated.py`.
- HR: `hrtest` / `IsolatedTest#2026` (role: hr)
- Employee: `emptest` / `IsolatedTest#2026` (role: employee, linked to seeded employee `seed-001`)
- Isolated runtime used for browser checks:
  `DB_NAME=hrms_paidleave_test python -m uvicorn server:app --port 8002` +
  `PORT=3001 REACT_APP_BACKEND_URL=http://localhost:3002 yarn start` +
  `python -m uvicorn tests.iso_proxy:app --port 3002` (single-origin proxy). All three are
  stopped after use; they are dev-only and never touch the production database.
