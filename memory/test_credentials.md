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
> (`HrAdmin@2109` still works in the isolated test databases, which seed their own
> admin user.)

## Admin Accounts (live DB `hrms_blubridge`)
- **HR Admin**: `admin` / `HrAdmin@2109` (role: hr) — 🔒 PINNED (user mandate 2026-09-21). NOTE: live hash changed by the user on 2026-12-24, so this may fail against the live DB.
- **System Admin**: `sysadmin` / `pass123` (role: system_admin)
- **Office Admin**: `workforce` / `Pass@123#` (role: office_admin)
- **Employee**: `user` / `pass123` (role: employee) — verified working 2026-12-28.

## Isolated database `hrms_aei_test` (2026-12-28, Employee Management + onboarding enhancements)
Seeded by `/app/backend/tests/seed_aei_isolated.py`. Synthetic data only.
- **HR Admin**: `aeiadmin` / `Test@12345` (role: hr, employee `aei-emp-3`)
- **New joinee**: `aeiuser` / `Test@12345` (role: employee, employee `aei-emp-6`, onboarding in progress — Aadhaar/PAN/Education uploaded, Passport-size Photograph pending)
- 6 synthetic employees, 6 departments, 13 teams, 11 designations.
- To use it: set `DB_NAME="hrms_aei_test"` in `/app/backend/.env` and restart the
  backend. **Always restore `DB_NAME="hrms_blubridge"` afterwards.**

## Isolated database `hrms_paidleave_test` (Paid Leave verification)
- **Admin**: `admin` / `HrAdmin@2109` (seeded by the paid-leave harness).

## Vigilance access (updated 2026-09-21)
- Vigilance Module is accessible to: Admin (full), and employees with **Team == "Vigilance"** OR **Designation == "Vigilance"** (own `uploaded_by` records only). Everyone else → 403 + menu hidden + Vigilance URL redirects to their Dashboard.
- `madhan.s` / `Vigil@123` and `dinesh.t` / `Vigil@123` are Vigilance (team+designation). `user` / `pass123` is a NORMAL employee → must be DENIED vigilance.
- Access verified by `/app/backend/tests/test_vigilance_access_matrix.py` (13/13).

> ⚠️ **NOTE (2026-05-17 TRUE ROOT CAUSE FIX):** The "admin password
> auto-reverts" bug was eliminated at source — pytest fixtures were
> re-seeding the admin user. Tests must never write to the live database.

## Paid Leave isolated verification (2026-12-29)
- Isolated backend ports used: 8099 (normal clock), 8098 (frozen clock via
  `tests/frozen_runtime.py`, env `FROZEN_IST`), DB `test_database`.
- Isolated seeded admin: `admin` / `pass123` (isolated DBs only — NOT the live password).
- Paid Leave fixtures: `tests/seed_paid_leave_test_data.py seed|cleanup` (TEST_PL_* records).
- LIVE preview logins verified 2026-12-29: `user` / `pass123` (employee),
  `sysadmin` / `pass123` (system_admin). LIVE HR `admin` password is user-changed and unknown —
  needed for the admin Paid Leave tab (HR-only).
