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
- `POST /api/auth/login` with `{ "email": "alex@example.com", "password": "Password123!" }`; returns `200`, a 12-hour access token by default, and public profile.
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

The registration and login pages use the shared Axios client. After login, the protected dashboard displays the account name and email. On refresh, the auth context checks the saved token against `/api/auth/me`; missing, expired, invalid, or revoked tokens send the visitor to login. The default JWT lifetime is 12 hours and can be changed with `JWT_ACCESS_TOKEN_MINUTES`. Only explicit application JWT failures clear the saved token; GitHub authorization errors and temporary API failures do not sign the user out. Temporary failures during session restoration show a retry action.

For this development-stage app, the short-lived access token is stored in `sessionStorage`, so it is scoped to the browser tab session. Browser storage is still readable by JavaScript and is vulnerable if the app has an XSS flaw; it is not fully secure. A production deployment should move authentication to Secure, HttpOnly, SameSite cookies (with CSRF protections) or a backend-for-frontend design.

## Tests

Use a working Python virtual environment:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The API tests use an isolated SQLite database to cover registration, duplicate/malformed input, password hashing, login, JWT profile access, logout revocation, and sanitized database failures. Apply the included migration to PostgreSQL and register a test account to verify records are persisted in your configured PostgreSQL instance.

## Project management

Project endpoints require `Authorization: Bearer <access-token>`:

- `POST /api/projects` creates a project and atomically grants its creator the `admin` role.
- `GET /api/projects` lists only projects assigned to the logged-in user.
- `GET /api/projects/<id>` and `GET /api/projects/<id>/members` require project membership.
- `PUT /api/projects/<id>` and `DELETE /api/projects/<id>` require the `admin` role.
- `POST /api/projects/<id>/members` assigns an existing account by email; `role` may be `member` or `admin`.
- `DELETE /api/projects/<id>/members/<user_id>` removes a member, but a project cannot be left without an administrator.

Example create request:

```powershell
$project = @{ name = 'Customer Portal'; description = 'Customer-facing web application'; repository_url = 'https://github.com/acme/customer-portal' } | ConvertTo-Json
$created = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/projects -ContentType 'application/json' -Headers $headers -Body $project
$created.project
```

Example assign an existing user:

```powershell
$member = @{ email = 'teammate@example.com'; role = 'member' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:5000/api/projects/$($created.project.id)/members" -ContentType 'application/json' -Headers $headers -Body $member
```

The `projects` table references its creator in `users`; `project_members` joins users to projects and enforces one membership per pair plus the `admin`/`member` role constraint. A project creator is only a project admin for the project they created; membership does not grant access to other projects.

## GitHub repository integration

The GitHub page uses the configured GitHub App connection to list repositories and verify access. Repository selection saves repository metadata to PostgreSQL for the signed-in application user; an internal project is optional. It does not download repository source code. The app's authorization callback uses a one-time, expiring state value tied to the signed-in application account. Repository listing and verification use GitHub repository metadata permissions.

Add these values to `backend/.env`:

```env
GITHUB_CLIENT_ID=your-github-app-client-id
GITHUB_CLIENT_SECRET=your-github-app-client-secret
GITHUB_CALLBACK_URL=http://127.0.0.1:5000/api/github/callback
GITHUB_TOKEN_ENCRYPTION_KEY=your-generated-fernet-key
GITHUB_API_VERSION=2022-11-28
```

Generate the encryption key in the backend virtual environment and keep it private; it encrypts GitHub access and refresh tokens stored in PostgreSQL:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

For expiring user tokens, the backend stores and refreshes the refresh token when GitHub supplies one. Connecting a repository requires a connected GitHub account. GitHub credentials remain on the backend and are never returned to the frontend.

The frontend keeps the repository browser on `/integrations/github`. Select a listed repository or paste a URL such as `https://github.com/owner/repository`, then click **Connect Repository**. No internal project is required. The backend verifies access through the GitHub App API, reads repository metadata and the default branch's latest commit SHA, and stores it in PostgreSQL for the authenticated user.

The authenticated endpoint `POST /api/github/repositories/associate` accepts either the listed repository's `owner` and `repository`, or a `repository_url`. An optional `project_id` can retain compatibility with project association, but the frontend does not require or send one. It returns repository ID, name, owner, full name, URL, description, default branch, visibility, and latest commit SHA. Metadata is stored in the existing `repository_imports` table with `connected_by_user_id`; a partial unique index prevents duplicate user-owned repository rows. `GET /api/github/repositories/metadata` returns the current user's saved rows.

```powershell
$body = @{ repository_url = 'https://github.com/octocat/Hello-World' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/github/repositories/associate -ContentType 'application/json' -Headers $headers -Body $body
```

The URL must use `github.com` and contain exactly an owner and repository name. Private repositories are accepted when the connected GitHub account can access them; inaccessible repositories return a not-found/access message, missing permissions return `403`, rate limits return `429` with a retry hint, and invalid URLs return `400`. The old `POST /api/github/repositories/import` endpoint returns `410 Gone` and does not download source code.

### Ingest and browse repository source files

Select **Ingest repository** on a saved repository card. The backend reads the selected branch's commit and Git tree, downloads supported text blobs, and stores their original relative paths and contents in PostgreSQL. The UI polls the ingestion status and displays discovered, supported, downloaded, skipped, and stored file counts plus source size. Select a stored file to view its contents. Re-ingesting the same commit is a no-op; changed commits reuse unchanged blobs where possible. Repository files are never executed.

The routes are authenticated and scoped to the connected user, or to a project member for project-linked repositories. Project administrators start ingestion. The routes use the repository metadata row's database ID:

- `POST /api/github/repositories/<repository_id>/ingest` with optional `{ "branch_name": "main" }` starts ingestion and returns `202`.
- `GET /api/github/repositories/<repository_id>/ingestion-status` returns stage and counters.
- `GET /api/github/repositories/<repository_id>/files?page=1&per_page=100` lists stored paths without returning file contents.
- `GET /api/github/repositories/<repository_id>/files/<file_id>` returns one stored file and its contents.

`imported_repository_files` stores `repository_import_id`, path, filename, extension, language, content, size, branch, commit, and content hashes. `repository_imports` tracks stage, progress, counts, bytes, and the last ingested commit. Default safety limits are 2,000 source files, 1 MiB per file, 25 MiB total, and 100,000 tree entries; configure `GITHUB_MAX_IMPORT_FILES`, `GITHUB_MAX_SOURCE_FILE_BYTES`, `GITHUB_MAX_IMPORT_BYTES`, and `GITHUB_MAX_TREE_ENTRIES` in `backend/.env`. Unsupported extensions, generated files, common build/dependency directories, environment/secret files, binary or invalid UTF-8 content, and oversized files are skipped. API and rate-limit errors mark the ingestion as failed with a displayed message.

To verify stored data in PostgreSQL, use the repository metadata row ID returned by the UI or `GET /api/github/repositories/metadata`:

```sql
SELECT path AS file_path, file_name, file_extension, language, branch_name, commit_sha,
       size_bytes AS file_size, imported_at AS created_at, updated_at
FROM imported_repository_files
WHERE repository_import_id = <repository_metadata_id>
ORDER BY file_path;
```

To verify the stored contents, select `file_content` in the application file viewer or query a specific path in `imported_repository_files`. The database table uses the existing column names `path`, `content`, and `size_bytes` for those fields.

### Analyze repository code structure

After ingestion completes, select **Analyze repository** on the saved repository card. Analysis runs against the stored branch and commit snapshot only; repository source code is parsed as text and never executed. Python uses the built-in AST. JavaScript, TypeScript/TSX, Java, SQL, HTML, and CSS use the bundled grammars from `tree-sitter-language-pack` (the dependency is included in `backend/requirements.txt`). Individual parser failures are saved in the analysis file results and do not stop other files.

The analysis stores language file counts, source-evidenced technologies, modules derived from repository folders, and code entities with their source path and line range. Results are keyed to the ingested commit and are not mixed across commits. An optional `force` value on the analyze request reruns that same commit, for example after updating the parser dependency:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/github/repositories/<repository_id>/analyze -ContentType 'application/json' -Headers $headers -Body '{"force":true}'
```

Analysis routes use the same authentication and repository/project access rules as ingestion:

- `POST /api/github/repositories/<repository_id>/analyze` starts analysis for the latest successfully ingested commit.
- `GET /api/github/repositories/<repository_id>/analysis-status` returns progress and commit SHA.
- `GET /api/github/repositories/<repository_id>/analysis` returns language counts, detected technology evidence, entity counts, routes, and database structures.
- `GET /api/github/repositories/<repository_id>/modules` lists folder-derived modules and evidence files.
- `GET /api/github/repositories/<repository_id>/entities?module_id=<id>` lists extracted symbols for the current commit or selected module.

The results are in `repository_analyses`, `repository_modules`, and `code_entities`. To check that the line references match the stored source, join an entity to its ingested file:

```sql
SELECT e.entity_type, e.name, e.file_path, e.line_start, e.line_end,
       e.commit_sha, f.content
FROM code_entities AS e
JOIN imported_repository_files AS f
  ON f.repository_import_id = e.repository_import_id
 AND f.path = e.file_path
 AND f.commit_sha = e.commit_sha
WHERE e.repository_import_id = <repository_metadata_id>
ORDER BY e.file_path, e.line_start;
```

The UI shows each entity's path and line span and each module's supporting file paths; use that query or the existing file viewer to compare the corresponding source lines. Framework detections include evidence file paths and line numbers, and dependency names alone do not count as proof of framework usage.

### Repository knowledge base and retrieval

The Knowledge Base panel appears below functional analysis for each technically analyzed repository. Select **Build knowledge base** to create path- and line-preserving chunks from parser entities, safe file context, and source-evidenced functional records. Large blocks get parent/child records and overlapping line-based pieces; unchanged hashes retain their existing vectors on a rebuild. Obvious secret files and source files containing recognized hard-coded credentials are skipped.

The default local model setup uses Ollama for both embeddings and grounded answer generation. The embedding model is `qwen3-embedding:0.6b` at 1,024 dimensions; the answer model is `qwen3:4b`. The backend sends batches to Ollama's `/api/embed` endpoint and chats to `/api/chat`. Both model names and the Ollama base URL are configurable in `backend/.env`. Ollama must be reachable from the Flask host.

Set the local models in `backend/.env` (no model credentials are sent to the frontend):

```dotenv
OLLAMA_BASE_URL=http://localhost:11434
RAG_EMBEDDING_PROVIDER=ollama
RAG_EMBEDDING_MODEL=qwen3-embedding:0.6b
RAG_EMBEDDING_DIMENSIONS=1024
RAG_VECTOR_DIMENSIONS=1024
OLLAMA_CHAT_MODEL=qwen3:4b
OLLAMA_NUM_CTX=8192
OLLAMA_TEMPERATURE=0.1
OLLAMA_NUM_PREDICT=900
RAG_GENERATION_PROVIDER=ollama
RAG_RERANKER_MODEL=Qwen3-Reranker-4B
RAG_RERANK_BASE_URL=http://127.0.0.1:8002
RAG_RERANK_API_KEY=
RAG_RERANK_API_STYLE=tei
```

Install both models on the Ollama host with `ollama pull qwen3-embedding:0.6b` and `ollama pull qwen3:4b`. The repository status panel reports server reachability and model availability. The answer service only receives retrieved source and functional evidence, keeps source citations, and limits context to the configured Ollama context window. Missing Ollama or models are reported as errors; the processing pipeline and question API remain unavailable until required models and the indexed commit are ready. The optional reranker remains independently configured and can be omitted.

### Changing the vector dimension

The currently deployed database has `vector(3072)` with an HNSW `halfvec(3072)` cosine index. The new migration `d870c4f29a61` changes that column and index to 1,024 dimensions. Back up the database before applying it. The migration preserves repository chunks and metadata but clears old-model vectors and marks them pending; rebuild the knowledge index after migration so vectors from different models are never mixed. It is not run automatically by Flask.

From PowerShell in `backend`, make a custom-format backup first (use your configured PostgreSQL connection/authentication):

```powershell
$env:PGHOST = Read-Host "PostgreSQL host"
$env:PGUSER = Read-Host "PostgreSQL user"
$env:PGSSLMODE = "require"
pg_dump -Fc -h $env:PGHOST -U $env:PGUSER -d neondb -f .\ollama-before-vector-migration.dump
```

`pg_dump` prompts for the database password when it is not available through your existing PostgreSQL password file/service configuration.

Then, after confirming both Ollama models are installed, apply the migrations and restart Flask:

```powershell
ollama pull qwen3-embedding:0.6b
ollama pull qwen3:4b
.\.venv-py310\Scripts\python.exe -m flask --app run.py db upgrade
```

The database is currently at Alembic revision `f6b91d03c527`; upgrading applies the pending `b27e6a41c905` processing-state migration followed by `d870c4f29a61`. No migration or data change is performed by the application at startup.

Authenticated API endpoints use the existing repository ownership/project-member checks. Build requires the repository owner or project admin; status/statistics/search require repository access:

- `POST /api/repositories/<repository_id>/knowledge-base/build` starts or resumes indexing; `{"force":true}` creates a new build version.
- `GET /api/repositories/<repository_id>/knowledge-base/status` returns current status and counts.
- `GET /api/repositories/<repository_id>/knowledge-base/statistics` returns chunk/model statistics.
- `POST /api/repositories/<repository_id>/search` with `{"question":"..."}` runs query understanding, keyword/dense retrieval, RRF, optional reranking, and evidence expansion.

To inspect persisted metadata and source locations:

```sql
SELECT chunk_type, embedding_status, count(*)
FROM repository_knowledge_chunks
WHERE repository_import_id = <repository_id>
  AND commit_sha = '<commit_sha>' AND branch_name = '<branch>'
GROUP BY chunk_type, embedding_status ORDER BY chunk_type, embedding_status;

SELECT chunk_type, file_path, start_line, end_line, entity_name, embedding_model, embedding_status
FROM repository_knowledge_chunks
WHERE repository_import_id = <repository_id> AND commit_sha = '<commit_sha>'
ORDER BY file_path, start_line;
```

The evaluation dataset and runner use actual Task_Tracker source paths:

```powershell
cd backend
.\.venv-py310\Scripts\python.exe scripts\evaluate_repository_rag.py --repository-id 3 --output evaluation\rag_retrieval_report.json
```

The committed `backend/evaluation/task_tracker_keyword_baseline.json` records the keyword-only baseline for the stored commit. Ollama semantic retrieval and the optional `voyage-code-4` comparison were not run as part of that evaluation. The report therefore measures the keyword path only; it is not a claim of production semantic retrieval quality.

### Analyze application functionality

After technical analysis completes for the current ingested commit, open the repository analysis card and choose **Analyze functionality**. This deterministic analysis links screens, frontend API calls, mounted backend routes, validation code, and database models using source evidence; it never executes repository code. Roles are reported only when explicit role declarations or checks appear in source. Missing role checks are presented as a limited static finding, not as proof that the running application has no access controls.

Functional results are versioned by repository and commit in `functional_analyses`, `functional_features`, `business_rules`, `functional_user_roles`, `functional_workflows`, `functional_workflow_steps`, and `functional_module_relationships`. Evidence records include source paths and line ranges. The UI lets you open an evidence reference and inspect the corresponding stored source lines.

The functional API uses the existing JWT and repository/project membership checks:

- `POST /api/repositories/<repository_id>/functional-analysis` starts analysis; send `{"force":true}` to create a new version for the same commit.
- `GET /api/repositories/<repository_id>/functional-analysis` returns the latest status and overview for the current commit.
- `GET /api/repositories/<repository_id>/features`, `/business-rules`, `/roles`, and `/workflows` return the commit-scoped records and their evidence.

To verify a result, compare its commit SHA to `repository_imports.last_imported_commit_sha`, open any evidence link in the UI, and confirm that its highlighted line range matches the named feature, validation, endpoint, or model in the stored file. The analysis is entirely source-based; inferred purpose or absence of explicit roles is labeled as an interpretation where appropriate.

### Test repository selection

1. Sign in and open **GitHub** from the sidebar.
2. Select a repository card or paste its URL, then click **Connect Repository**. Confirm the success message and metadata card show owner/name, ID, default branch, visibility, and latest commit SHA. Refresh the page and confirm the saved repository is still displayed.
3. Click **Ingest repository** on a saved repository. Wait for **Completed**, confirm the counters, open a file, then run the SQL query above to inspect its path and commit in PostgreSQL.
4. In the URL field, enter `https://github.com/octocat/Hello-World` and connect it. Try `https://github.com/owner` or a repository your GitHub account cannot access to see validation and access errors. Reconnect the same repository and confirm it remains a single metadata row for your account.

### View backend logs

The backend writes application and HTTP access logs to `backend/logs/app.log` (rotated automatically). From a second PowerShell window, run:

```powershell
cd backend
Get-Content .\logs\app.log -Tail 50 -Wait
```

GitHub OAuth progress and failures are logged by stage. One-time OAuth codes and state values are redacted from access logs.
