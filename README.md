# AI Functional Application Assistant

A React dashboard connected to a modular Flask API. The current phase implements the dashboard and service health endpoints; repository analysis, authentication flows, and database-backed features are future work.

## Prerequisites

- Node.js 18+ and npm
- Python 3.10+

## Run locally

1. In `backend`, create a local `.env` from `.env.example`. Set separate random values for `SECRET_KEY` and `JWT_SECRET_KEY`. `DATABASE_URL` can point at PostgreSQL when it is available; the default development fallback is in-memory SQLite because database-backed features are not active yet.
2. Install and start Flask:

   ```bash
   cd backend
   python -m venv .venv
   # Windows: .venv\Scripts\Activate.ps1
   # macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   python run.py
   ```

   The API listens on `http://127.0.0.1:5000`.
3. In another terminal, create `frontend/.env` from `frontend/.env.example`, then install and start Vite:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

   Open the Vite URL, normally `http://127.0.0.1:5173`. The dashboard checks the API on load; use **Test connection** to retry manually.

## API endpoints

- `GET /api/health` returns `{ "status": "success", "message": "Flask API is working!" }`.
- `GET /api/info` returns application name, framework, API version, and server status.
- Unknown routes and unsupported methods return JSON errors.

Set `VITE_API_BASE_URL` in `frontend/.env` to change the API base URL. Set `FRONTEND_ORIGIN` in `backend/.env` to the exact browser origin allowed by CORS.
