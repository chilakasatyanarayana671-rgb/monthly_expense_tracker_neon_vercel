# Smart Life Planner

A Flask personal planner and expense tracker on PostgreSQL. One Super Admin manages accounts and feature access. Each account has its own expenses, budget, diary and timetable.

## Local setup on Windows

Run these commands from the repository root. Python 3.13 is the Vercel target.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

In the ignored `.env`, set `DATABASE_URL` to your local PostgreSQL or disposable Neon branch connection string, `SECRET_KEY` to a fixed random value, and `SUPER_ADMIN_EMAIL` to the owner address. Neon URLs should use SSL. Use the same secret between instances of one environment and a different secret and database for each environment. Use localhost HTTP for local development. Set `SECURE_COOKIES=1` if you host behind HTTPS outside Vercel.

For an **empty database**, create the owner with a password prompt.

```powershell
.\.venv\Scripts\python.exe migrate_admin.py --bootstrap --apply
```

For an **existing database**, use the migration below. Start Flask after applying the schema.

```powershell
.\.venv\Scripts\python.exe test_db.py
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000/login` and sign in with the owner's application password. The administration workspace is at `/admin/`. The existing `/` route opens the owner's personal planner.

## Upgrade an existing Neon database

1. Rehearse on a private Neon branch or database copy. Keep preview deployments protected because a production copy may contain personal records.
2. In the Neon SQL Editor, run the following read-only query using your actual owner address. Verify the returned ID belongs to the existing account you control. Use the owner's current application password.

   ```sql
   SELECT id, name, created_at
   FROM users
   WHERE lower(btrim(email)) = 'owner@example.com';
   ```

3. Set `DATABASE_URL` and `SUPER_ADMIN_EMAIL` for the database you intend to migrate. Stop writes and restrict access to old deployments before production cutover. Take a backup or create a recovery branch. The migration acquires an exclusive table lock and applies the schema and promotion in one transaction. Use a direct Neon connection for the migration when available. The app can use a pooled URL.
4. Run the following command only after confirming the target database and the owner ID.

   ```powershell
   $ownerId = Read-Host 'Verified Super Admin user ID'
   .\.venv\Scripts\python.exe migrate_admin.py --owner-id $ownerId --apply
   ```

5. Deploy the updated app and reopen access after verifying the checklist below. Retire or restrict older deployment URLs because the older Flask code does not enforce the upgraded authorization rules.

The first upgrade leaves legacy accounts active and keeps their existing records, including profile images and budgets. Legacy accounts may have a blank approval date. New registrations are pending. Diary and timetable are disabled by default for normal users, including legacy users, and can be enabled individually. The new version intentionally requires all users to sign in again. Re-running the migration with the same owner ID is supported. It refuses a mismatched owner or duplicate normalized emails. The protected Super Admin email cannot be edited in the app. For an existing installation, use this migration rather than the generic `setup_db.py` schema helper.

## User management

- **Pending Approvals** lets you approve or reject registration requests individually or in bulk. Verify the applicant and email ownership through a trusted channel before approving. This app uses its own passwords, with no Google sign-in or automated email verification.
- **Add User** creates an active account and accepts a temporary password. Share it directly through a private channel. Users must change it before opening planner features. The password reset workflow has the same requirement and revokes existing sessions.
- **User Management** supports search, sorting, filtering and pagination. Use **Manage** or **Permissions** on a user row. Expense actions and reports require the expense tracker. Password changes and logout remain available even when planner permissions are disabled.
- **Delete** is reversible. **Restore** returns the account to its status before deletion. **Unblock** reactivates blocked users. Rejected users can be activated manually.
- **Permanently delete** is available under **Deleted Users → Manage**. Type `DELETE` and confirm to erase the account and its planner records from the live database. This action cannot be undone in the app. Database backups follow your provider's retention settings.
- **Activity Logs** shows recent account administration and login results in IST. Planner content is available only to its owner.

## Run the automated tests

Use a disposable PostgreSQL database whose role can create schemas. The test suite creates and removes its own randomly named schemas. It requires an explicit `TEST_DATABASE_URL` for integration tests. Run the connectivity check with the app's normal `DATABASE_URL`.

```powershell
$env:TEST_DATABASE_URL = 'postgresql://postgres:YOUR_TEST_PASSWORD@127.0.0.1:5432/smart_planner_test'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Remove-Item Env:TEST_DATABASE_URL
.\.venv\Scripts\python.exe -m compileall -q app.py admin.py security.py database.py migrate_admin.py tests
```

## GitHub and Vercel rollout

Review the changes and confirm the ignored file check lists only `.env.example`. Substitute your branch name if your project uses a different naming convention.

```powershell
git status --short
git ls-files .env .env.example
git switch -c smart-life-planner-admin
git add -- .env.example .python-version README.md IMPLEMENTATION_STATUS.md app.py admin.py security.py migrate_admin.py requirements.txt schema.sql setup_db.py test_db.py static templates tests
git diff --cached --check
git diff --cached --stat
git commit -m "Add Super Admin and role-based planner access"
git push -u origin smart-life-planner-admin
```

1. Keep `app.py` at the Vercel project root and use Flask detection. Set `DATABASE_URL`, `SECRET_KEY`, and `SUPER_ADMIN_EMAIL` under Settings → Environment Variables for each deployment environment. Give previews a disposable database and a separate secret. Enable Vercel's system environment variables so the app can recognize its proxy and apply Secure session cookies.
2. Apply the migration to the preview database before opening the preview. Deploy the branch through the Git integration. The repository uses `.python-version` for the runtime and `requirements.txt` for dependencies. [Vercel Flask guide](https://vercel.com/kb/guide/ship-a-flask-app-on-vercel)
3. On the preview URL, check `/api/db-status`, owner login, guest registration, approval, password reset, session invalidation, and private planner access. Refresh after sign-in, test over HTTPS on a mobile viewport, and open the same production hostname for all sign-in and form tests.
4. When ready for the approved production cutover, restrict the old app, migrate the production database, merge the verified branch, and let the Git integration deploy the configured production branch. Verify owner sign-in, protected routes, and account recovery before reopening access.

On a CSRF error, open a fresh form on the selected hostname and try again with cookies enabled. Check the fixed secret, HTTPS and proxy settings if the error repeats immediately. Chart.js still loads from a CDN for category charts; transaction history and daily totals render server-side.
