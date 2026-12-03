# Implementation status

The upgrade is implemented in the existing Flask project. The production Neon connection was used only for read-only checks. No production migration, GitHub push or Vercel deployment was performed.

## What shipped

| Area | Implementation |
| --- | --- |
| Accounts | Pending self-registration, owner-only approval, rejection, manual creation, name and email editing, bulk approval/rejection/blocking, soft deletion and restoration to the prior status. |
| Owner | Explicit promotion by verified ID and configured email. The database enforces a single Super Admin and protects the account's role, active status and email. |
| Administration | Overview, user growth, recent registrations, filtering, sorting and pagination, account actions, feature toggles, and administrative and login logs. |
| Personal planner | User-scoped expense CRUD, month/category/text filters, daily totals, budget, category charts, diary, timetable and profile. Diary and timetable are initially off for normal users. |
| Security | Account status and session version checked on protected requests, row locks on authenticated writes, forced password changes after resets, PostgreSQL-based login throttling, CSRF protection, HTTPS session cookies on Vercel, no-store headers and bounded image decoding/re-encoding. Administrative forms use parameterized SQL and log fixed action descriptions without credentials. |
| Deployment | Existing root Flask entry point and templates, PostgreSQL storage, Python 3.13 target and no persistent server filesystem or background worker. |

## Files

- **Created** `admin.py`, `security.py`, `migrate_admin.py`, `.python-version`, `tests/test_upgrade.py`, `IMPLEMENTATION_STATUS.md`, the templates under `templates/admin/`, and the budget, password, registration-success and request-error templates.
- **Updated** `app.py`, `schema.sql`, `setup_db.py`, `test_db.py`, `requirements.txt`, `.env.example`, `README.md`, the existing templates, `static/css/style.css` and `static/js/app.js`. The existing ignore rules already exclude `.env`.

## Database and verification

- The read-only Neon schema inspection confirmed the expected `expense_date`, `entry_date`, `day_of_week`, time, profile image and user fields. A follow-up read-only check found zero duplicate normalized email addresses, zero non-normalized addresses and zero profiles with only the legacy text picture field populated.
- The additive migration creates account status, role, permission, approval and session fields and adds indexes, a protection trigger, and tables for administration logs, login activity and rate limits. Legacy users keep active access to their existing records. Rehearsal against local PostgreSQL 17 verified data preservation and an idempotent re-run.
- All 8 automated tests passed against local PostgreSQL 17 (21.4 seconds). The suite exercises registration, approval and rejection, owner access, manual creation and edits, resets and forced password changes, bulk blocking, session invalidation, restore, permissions, expense isolation and CRUD, budget calculations, diary and timetable, profile pictures, login throttling, template rendering and CSRF. The HTTPS proxy test uses Flask's test client.
- A fresh-database bootstrap and Flask startup smoke test ran locally with a database health request and login page request. Python compilation, dependency consistency and Git whitespace checks were run.
- Hosted Vercel and live browser or mobile verification remain pending. Local tests ran under Python 3.15.2. The configured Vercel Python 3.13 build should be checked in Preview.

## Operating notes

- Registration and password resets use application credentials. The administrator confirms identity through a trusted channel and shares temporary passwords privately. There is no automated email verification, approval email or Google sign-in.
- The activity interface shows the latest 30 rows per stream. Login throttling uses fixed 15-minute source and account windows and may temporarily affect users sharing a source IP. The expense category chart uses the existing Chart.js CDN.
- Complete the preview and production setup using [README.md](README.md). It includes the exact commands for owner promotion, local tests, GitHub and the Vercel rollout.
