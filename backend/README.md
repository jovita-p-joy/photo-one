# Photo One — Backend

FastAPI + PostgreSQL 16. All commands below are **PowerShell**, run from `backend\`.

```powershell
cd C:\Projects\photo-one\backend
```

## 1. Create and activate the virtual environment (Python 3.12)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Your prompt should now start with `(.venv)`.

### Fix: "running scripts is disabled on this system"

PowerShell blocks `Activate.ps1` by default. Allow local scripts for your user (one-time):

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

Or allow it only for the current PowerShell window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Then run `.\.venv\Scripts\Activate.ps1` again.

## 2. Install requirements

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 3. Configure the database connection

```powershell
Copy-Item .env.example .env
notepad .env
```

Replace `CHANGE_ME` with your postgres password. If it contains special characters
(`@ : / # %` …), URL-encode them (e.g. `@` → `%40`). `.env` is gitignored; never commit it.

## 4. Create the database

```powershell
python scripts\create_db.py
```

Prints `Database "photo_one" created.` the first time and `already exists.` after that.

## 5. Run the server

```powershell
uvicorn app.main:app --reload
```

Check it in a second PowerShell window (or open the URL in a browser):

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Expected: `status : ok` and `database : ok`. `database : error` means Postgres isn't
reachable or the password/URL in `.env` is wrong. Interactive API docs: http://127.0.0.1:8000/docs

## 6. Run the tests

```powershell
pytest
```

`test_health_with_real_database` needs Postgres running and `photo_one` created (step 4).
