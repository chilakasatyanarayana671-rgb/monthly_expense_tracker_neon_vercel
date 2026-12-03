# ExpenseFlow — Neon + Vercel

Keep your original folder and SQLite database as a backup. This ZIP does not contain credentials, virtual environments, or private data. Existing SQLite records are not migrated automatically.

## Local setup (Windows PowerShell)
Extract the ZIP, open the project folder in VS Code, then run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```
Edit `.env`: paste your Neon pooled PostgreSQL URL and your existing secret key (or generate one with `python -c "import secrets; print(secrets.token_hex(32))"`). Never commit `.env`.

```powershell
.\.venv\Scripts\python.exe test_db.py
.\.venv\Scripts\python.exe setup_db.py
.\.venv\Scripts\python.exe app.py
```
The setup script is required once, including for existing Neon tables. It adds a BYTEA column for profile photos without deleting data. It expects the previously supplied Neon schema (expense_date, entry_date, day_of_week, profile_picture). If your existing schema differs, stop and inspect it rather than dropping tables.

Open http://127.0.0.1:5000/api/db-status and check for `connected`. Then open http://127.0.0.1:5000 and test registration, login, expense CRUD, diary, timetable and profile photo upload/removal. Photos are resized and stored in Neon, not on the Vercel filesystem; they consume database quota. Chart.js requires internet access.

## Deploy
Push the project contents to a private GitHub repository (app.py must be at repository root). Check that .env is not tracked. Import the repository in Vercel, choose Flask if prompted, and add DATABASE_URL and SECRET_KEY in Project Settings > Environment Variables before deploying. Run setup_db.py locally against the same database first. Check /api/db-status on the deployed URL and repeat the feature tests. Use the same secret across deployments. Vercel Hobby is for personal non-commercial projects; monitor free-tier usage.

## Verification
Python syntax checked. Live PostgreSQL, browser flows and Vercel deployment were not tested in the build environment. No live credentials were used.
