# PERMANENT TESTING SAFEGUARD — BluBridge HRMS (effective 2026-12-29)

Synthetic test records must never reach the operational database (`hrms_blubridge`).
This is binding on every future development and testing activity.

## 1. How it is enforced in code

`/app/backend/tests/conftest.py` (applies to every pytest run, autouse, session scope):
- Creates its Motor client **inside the session event loop** and rebinds `server.db`,
  `server.client`, the module handles of `paid_leave_v2`, `employee_additional_info` and
  `policy_compliance`, **and** every already-imported test module that did
  `from server import db`. Old fixtures therefore write to the isolated database even
  though they still import `db` the old way.
- Refuses to start if the chosen test database is the operational one.
- Stubs `send_email*` so no real mail leaves a test run.
- Stamps the session with `HRMS_TEST_RUN_ID` and sweeps the isolated database before AND
  after the session, so an interrupted or failing run cannot leave residue.
- Default isolated database: `hrms_test_session` (override with `HRMS_TEST_DB`).
- Escape hatch for a deliberate read-only live check: `HRMS_TEST_ALLOW_LIVE_DB=1` on that
  single command. Never use it for a test that writes.

`/app/backend/tests/isolated_runtime.py` — harness for standalone (non-pytest) scripts:
`async with isolated_db("suite") as rt:` gives a dedicated database, tags every document
it inserts with a unique `test_run_id`, sweeps stale tags from earlier interrupted runs,
and cleans up in `finally`, `atexit` and on SIGINT/SIGTERM.

`/app/backend/tests/test_testing_safeguard.py` — 4 checks proving the redirection works,
including that a write performed through a module-level `db` handle never appears in
`hrms_blubridge`.

## 2. Rules for every future testing cycle
1. Mutation tests run against an isolated database only — never the preview/operational DB.
2. Browser verification that must write data runs on a dedicated runtime
   (`DB_NAME=hrms_<feature>_test` in `backend/.env`), and `DB_NAME` is restored to
   `hrms_blubridge` immediately afterwards.
3. Synthetic employees, uploads, photographs, field configurations and notifications are
   removed at the end of the cycle; `test_run_id` makes leftovers findable.
4. No real email, push, payment or payroll action may be triggered from a test.
5. Live data is read-only for investigation; any change to live data needs an explicit
   request, a provenance check, a recovery backup and an audit entry
   (see `cleanup_synthetic_records.py` / `cleanup_module_residue.py` for the pattern).

## 3. Cleanup tooling
- `tests/inventory_test_data.py` — read-only inventory → `/app/memory/test_data_inventory.json`.
- `tests/cleanup_synthetic_records.py` — synthetic employees + dependents (dry run by
  default, `--apply` to execute, backup + audit entry always).
- `tests/cleanup_module_residue.py` — synthetic tickets, notifications, test accounts and
  abandoned form-builder trial fields (same safety pattern).
- Recovery backups: `/app/memory/backups/`.

## 4. Known data-quality items deliberately NOT changed
- Genuine employee **Venkata Chaithanya Y (EMP0034)** has the login display name
  "Test User". It is a real account; only HR should correct the display name.
- QA-era entries attached to genuine employees (star adjustments on Aparna A / EMP0004,
  "TEST iter42" leave and late records on Kasper / EMP0050) touch real balances and
  history; they were reported, not reversed.
- 19 orphan `onboarding` rows and other orphan references belong to employees deleted
  through the normal HR flow; they are not synthetic.
