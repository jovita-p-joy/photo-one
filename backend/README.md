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

## 3. Configure `.env`

```powershell
Copy-Item .env.example .env
notepad .env
```

- `DATABASE_URL`: replace `CHANGE_ME` with your postgres password. If it contains special
  characters (`@ : / # %` …), URL-encode them (e.g. `@` → `%40`).
- `JWT_SECRET` and `SIGNING_SECRET`: two **different** random values. Make each with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- `ENVIRONMENT=development` on your laptop (enables `scripts\dev_mark_paid.py`).

`.env` is gitignored; never commit it. Every other limit (upload size, rate limits, job
timeout, URL expiry…) has a default in `app\config.py` and can be overridden here.

## 4. Create the database and its tables

```powershell
python scripts\create_db.py
alembic upgrade head
```

`create_db.py` prints `Database "photo_one" created.` the first time and `already exists.`
after that. `alembic upgrade head` creates/updates the tables (`db\schema.sql` is the same
schema in plain SQL).

## 5. Run the API and the worker (two PowerShell windows)

```powershell
# window 1: the API
uvicorn app.main:app --reload
```

```powershell
# window 2: the worker (processes uploaded photos). Ctrl+C to stop.
python -m app.worker
```

Check the API: `Invoke-RestMethod http://127.0.0.1:8000/health` should show `status : ok` and
`database : ok`. Interactive API docs: http://127.0.0.1:8000/docs

Wait for the worker to print `models loaded` (the face and background models load once).

## 6. Try an upload

With both running, in a third window:

```powershell
.\scripts\try_upload.ps1 -Photo tests\fixtures\face_front.jpg
```

It creates a guest order, uploads the photo, waits for the worker, prints the check report,
saves the watermarked previews to `storage\try\`, and prints the command that marks the order
paid (development only) so you can list and download the final files.
Other documents: `-Country GB -Document gb-passport` (slugs: `GET /api/countries`).
If PowerShell refuses to run the script, see "running scripts is disabled" above.

## 7. Create an admin

```powershell
python scripts\create_admin.py admin@example.com
```

It asks for the password twice at a hidden prompt (never on the command line).

## 8. Run the tests

```powershell
pytest
```

Database tests use a separate database, `photo_one_test`, created and migrated automatically:
your real data is never touched. They need Postgres running. `tests\test_flow.py` (the full
flow with the real engine) needs `tests\fixtures\face_front.jpg` and the models.

## API overview

| Endpoint | Who | What |
|---|---|---|
| `POST /api/auth/register` · `login` · `logout`, `GET /api/auth/me` | anyone | session = httpOnly cookie |
| `POST /api/orders` | anyone (guests send `email`) | `{country_code, document_slug, subject: adult\|child\|infant, declarations, email?}` |
| `GET /api/orders` | accounts | order history |
| `GET /api/orders/{id}` | owner / admin | order + `latest_photo_id` |
| `POST /api/photos` | owner | multipart `order_id` + `file` (JPEG/PNG/HEIC) → 202 `{photo_id}` |
| `GET /api/photos/{id}` | owner / admin | poll: `job.status` queued/processing/done/failed, then `report` |
| `GET /api/orders/{id}/files` | owner / admin | signed URLs: previews always, finals once paid |
| `GET /api/files/{id}?exp&sig` | holder of a signed URL | the file (expires in 5 min) |

Files live in `backend\storage\` (gitignored, private): nothing there is served directly.