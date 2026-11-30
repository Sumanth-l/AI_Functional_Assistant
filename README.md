# AI Functional Application Assistant

React dashboard and Flask API with PostgreSQL-backed account registration, password authentication, and JWT-protected routes.

## Prerequisites

- Node.js 18+ and npm
- Python 3.10+
- PostgreSQL 14+

## Configure PostgreSQL

Create a PostgreSQL database named `ai_functional_assistant` using pgAdmin or `psql`:

```sql
CREATE DATABASE ai_functional_assistant;
```

Copy `backend/.env.example` to `backend/.env`, then replace the example database username and password with a real PostgreSQL role and password. URL-encode reserved characters in the password. Use separate, randomly generated values for `SECRET_KEY` and `JWT_SECRET_KEY`; never commit `.env`.

```env
DATABASE_URL=postgresql+psycopg://<db-user>:<url-encoded-password>@localhost:5432/ai_functional_assistant
```

Database credentials must be valid before registration/login can use PostgreSQL. The Flask health endpoint remains available when the database is down, while auth endpoints return a sanitized `503` response.

## Start the backend (Windows PowerShell)

From the repository root:

```powershell
cd backend
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:FLASK_APP = 'run.py'
.\.venv\Scripts\python.exe -m flask db upgrade
.\.venv\Scripts\python.exe run.py
```

If you already have a working virtual environment, use its Python executable instead. The API listens at `http://127.0.0.1:5000`.

## Start the frontend

In a second terminal:

```powershell
cd frontend
npm install
npm run dev -- --host localhost
```

Open `http://localhost:5173`. The API base URL is configured through `frontend/.env` as `VITE_API_BASE_URL=http://127.0.0.1:5000/api`. Flask CORS allows the configured `FRONTEND_ORIGIN` from `backend/.env`.

## Database schema and migrations

- `users`: integer ID, full name, case-normalized unique email, Werkzeug password hash, created/updated timestamps, and active flag.
- `token_blocklist`: JWT token IDs (JTI) revoked by logout, so a logged-out token can no longer access protected routes.

After changing models, create and apply migrations:

```powershell
$env:FLASK_APP = 'run.py'
python -m flask db migrate -m "describe schema change"
python -m flask db upgrade
```

The initial migration is included in `backend/migrations/versions`.

## Authentication API

- `POST /api/auth/register` with `{ "full_name": "Alex Morgan", "email": "alex@example.com", "password": "Password123!" }`; returns `201` and a public profile.
- `POST /api/auth/login` with `{ "email": "alex@example.com", "password": "Password123!" }`; returns `200`, a 15-minute access token, and public profile.
- `GET /api/auth/me` requires `Authorization: Bearer <access-token>` and returns the logged-in profile.
- `POST /api/auth/logout` requires the same bearer token, revokes it, and returns `200`.

Registration requires an email-shaped address and a password with 8–128 characters including uppercase, lowercase, number, and symbol. Duplicate email returns `409`; invalid input returns `400`; invalid credentials or token returns `401`.

PowerShell examples:

```powershell
$body = @{ full_name = 'Alex Morgan'; email = 'alex@example.com'; password = 'Password123!' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/auth/register -ContentType 'application/json' -Body $body

$credentials = @{ email = 'alex@example.com'; password = 'Password123!' } | ConvertTo-Json
$session = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/auth/login -ContentType 'application/json' -Body $credentials
$headers = @{ Authorization = "Bearer $($session.access_token)" }
Invoke-RestMethod -Uri http://127.0.0.1:5000/api/auth/me -Headers $headers
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/auth/logout -Headers $headers
```

## Frontend authentication behavior

The registration and login pages use the shared Axios client. After login, the protected dashboard displays the account name and email. On refresh, the auth context checks the saved token against `/api/auth/me`; missing, expired, invalid, or revoked tokens send the visitor to login. Sign out revokes the token on the server and clears browser state.

For this development-stage app, the short-lived access token is stored in `sessionStorage`, so it is scoped to the browser tab session. Browser storage is still readable by JavaScript and is vulnerable if the app has an XSS flaw; it is not fully secure. A production deployment should move authentication to Secure, HttpOnly, SameSite cookies (with CSRF protections) or a backend-for-frontend design.

## Tests

Use a working Python virtual environment:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The API tests use an isolated SQLite database to cover registration, duplicate/malformed input, password hashing, login, JWT profile access, logout revocation, and sanitized database failures. Apply the included migration to PostgreSQL and register a test account to verify records are persisted in your configured PostgreSQL instance.
