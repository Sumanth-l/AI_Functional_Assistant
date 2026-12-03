# AI Functional Assistant

AI Functional Assistant helps people understand an existing software application by asking questions about its analyzed source code. It connects to GitHub, processes a selected repository commit, and answers in clear language using implementation evidence.

The application is intended for project managers, business analysts, product managers, support teams, and developers who need to understand features, workflows, rules, APIs, data models, and dependencies without manually tracing every part of a codebase.

## Why this project exists

Questions about an existing application often come up during client meetings, support calls, and requirements workshops. Finding a reliable answer can mean searching documentation and tickets, navigating frontend and backend code, or waiting for a developer to trace the workflow. The assistant brings that evidence into one searchable workspace and explains what the analyzed commit shows. If evidence is insufficient, it reports that instead of filling gaps with assumptions.

## Features

- **GitHub repository access:** Connect GitHub, list accessible repositories, validate repository access, and save repository metadata. Access remains scoped to the authenticated user or the user's project membership.
- **Source ingestion:** Download supported text files from a selected branch and commit into PostgreSQL. Files are filtered for unsupported types, generated or dependency directories, secrets, binary data, and configured size limits. Repository code is never executed.
- **Code structure analysis:** Detect languages and evidence-backed technologies; identify modules, functions, classes, components, routes, services, imports, and database structures. Python uses its AST; supported JavaScript and TypeScript analysis uses Tree-sitter. Prisma schemas are parsed when present.
- **Functional analysis:** Connect source-supported user actions, APIs, backend code, data operations, workflows, business rules, and roles. Findings retain source paths and line evidence and are scoped to the analyzed commit.
- **Searchable repository knowledge:** Build source and functional chunks with commit, branch, file, line, and module metadata. PostgreSQL stores the chunks and vectors through pgvector.
- **Evidence-based questions:** Combine PostgreSQL keyword search and pgvector semantic search, fuse rankings, reconstruct relevant context, and ask Ollama to produce a concise grounded response. Source evidence remains available to inspect.
- **Business and enhancement questions:** Ask about workflows, rules, roles, limitations, dependencies, and proposed changes. Answers are grounded in retrieved repository evidence; graph traversal follows verified relationships but does not guarantee an exhaustive assessment of every future change impact.
- **Dependency exploration:** Build a commit-scoped in-memory graph from verified relationships and provide forward/reverse BFS and DFS traversal services. These services only follow relationships supported by stored evidence.
- **Whole-application functional PDF:** From the repository-ready view, generate a downloadable PDF from the completed analysis for the entire application. The document includes the available overview, modules, workflows, rules, roles, APIs, data structures, integrations, dependencies, diagrams, and evidence coverage. Unsupported sections are identified as unavailable rather than fabricated.
- **Projects and access control:** Create projects, assign members, and restrict project-linked repositories and analysis to authorized users. Authentication uses JWTs.

## Technology stack

| Area | Technology in the current source | Purpose |
| --- | --- | --- |
| Frontend | React 18, Vite 6, React Router, Axios | Workspace, repository processing status, analysis views, and API requests |
| Backend | Python 3.10+, Flask 3, Flask-SQLAlchemy, Flask-Migrate | Authenticated API, ingestion, analysis, retrieval, and orchestration |
| Database | PostgreSQL, Psycopg 3, SQLAlchemy | Application accounts, projects, repositories, analysis, source files, and knowledge records |
| Vector search | pgvector; 1,024-dimensional vectors and an HNSW halfvec cosine index | Store and rank semantic embeddings |
| Embeddings | Ollama `qwen3-embedding:0.6b` by default; Cloudflare Workers AI is also supported | Convert source chunks and questions into vectors |
| Answer generation | Ollama `qwen3:4b` by default | Generate an answer from retrieved evidence |
| Repository provider | GitHub | Authorize access, list repositories, and fetch selected repository content |
| PDF output | ReportLab | Render the whole-application functional documentation PDF |

Embedding selection depends on the backend environment. The checked-in `backend/.env.example` defaults to Ollama. Cloudflare is an optional embedding provider; it does not replace Ollama for answer generation in the current implementation. The app's configured models can differ from these defaults, so use the values in your own backend environment without sharing the secret fields.

## Architecture

```mermaid
flowchart LR
    User[User] --> UI[React + Vite workspace]
    UI -->|JWT-authenticated API requests| API[Flask API]
    GitHub[GitHub] <-->|OAuth and repository API| API
    API --> Ingest[Ingestion and analysis services]
    Ingest -->|source files, analysis, chunks| DB[(PostgreSQL + pgvector)]
    API -->|embed source chunks and questions| Embed[Configured embedding provider<br/>Ollama or Cloudflare]
    Embed --> DB
    UI -->|question| API
    API --> Retrieve[Keyword + vector retrieval<br/>RRF + context reconstruction]
    DB --> Retrieve
    Retrieve -->|selected evidence| LLM[Ollama qwen3:4b]
    LLM --> API
    API -->|grounded answer + evidence| UI
    API -->|analyzed records| PDF[ReportLab whole-application PDF]
    PDF --> UI
```

The frontend does not receive GitHub or embedding credentials. Flask enforces JWT authentication and repository/project authorization, calls GitHub and the selected embedding provider, and reads or writes PostgreSQL. Ollama performs local answer generation. When Cloudflare is selected for embeddings, question embeddings also use that configured embedding provider while answer generation stays with Ollama.

## Repository processing

After a repository is connected, the processing dashboard runs the required stages in order for the selected commit:

1. Validate saved repository metadata.
2. Ingest supported source files.
3. Analyze code structure.
4. Analyze application functionality.
5. Build the knowledge index and embeddings.

The stage status is persisted so refreshes retain progress. Processing can resume from completed stages, and a failed stage can be retried. Questions and the whole-application PDF are available after processing is ready.

## How retrieval-augmented generation works

RAG means **Retrieval-Augmented Generation**. Rather than asking a language model to answer from general knowledge alone, the backend retrieves evidence from the selected repository snapshot first and provides that evidence to the model.

1. The GitHub integration reads the selected branch and commit. Ingestion preserves source paths and line context while filtering unsupported, generated, binary, secret-bearing, and oversized files.
2. The analyzer extracts code entities and functional evidence. The chunker creates searchable source and functional chunks with repository, project, branch, commit, file, line, and module metadata.
3. **Embedding generation** turns each chunk into a numeric vector and saves it in the `embedding` column. The default provider is Ollama with `qwen3-embedding:0.6b`; Cloudflare Workers AI with `@cf/qwen/qwen3-embedding-0.6b` is supported. Both currently use 1,024 dimensions.
4. When a user asks a question, query understanding prepares search variants. PostgreSQL full-text keyword search and pgvector semantic search find candidates. Reciprocal Rank Fusion combines the ranked candidates; an optional configured reranker can further order them.
5. Context reconstruction selects relevant chunks and nearby, parent, or explicitly related evidence without crossing repository, branch, project, or commit boundaries.
6. **Answer generation** sends the question and selected evidence to Ollama's chat API using the configured `OLLAMA_CHAT_MODEL` (default `qwen3:4b`). The answer instructions require grounded, concise language. The UI displays the answer and lets the user inspect supporting evidence.

Embedding generation is the indexing step that prepares chunks and questions for semantic comparison. Answer generation happens later and uses retrieved evidence to formulate a response. If the configured embedding provider is unavailable, the keyword search path can still run where the endpoint permits it; the response reports whether retrieval was hybrid or keyword-only. Insufficient evidence is reported instead of inventing behavior.

## Project layout

```text
AI-Functional-Assistant/
|-- README.md
|-- backend/
|   |-- app/
|   |   |-- models/           # SQLAlchemy models for users, projects, repositories, and analysis
|   |   |-- routes/           # Authenticated Flask API endpoints
|   |   |-- services/         # GitHub, ingestion, analysis, RAG, graph, and PDF services
|   |   |-- config.py         # Environment-backed application configuration
|   |   |-- extensions.py     # SQLAlchemy, JWT, and Flask-Migrate extensions
|   |   `-- __init__.py       # Flask app factory, CORS, and logging setup
|   |-- migrations/           # Alembic configuration and schema revisions
|   |-- scripts/              # Developer and evaluation utilities
|   |-- evaluation/           # Retrieval evaluation data and reports
|   |-- tests/                # Backend unit and API tests
|   |-- requirements.txt      # Runtime dependencies
|   |-- requirements-dev.txt  # Runtime dependencies plus pytest
|   `-- run.py                # Local Flask entry point
`-- frontend/
    |-- src/
    |   |-- components/       # Repository, analysis, and processing panels
    |   |-- context/           # Frontend authentication context
    |   |-- pages/             # Login, registration, projects, and repository pages
    |   |-- services/          # Authenticated API clients
    |   |-- App.jsx            # Application routes
    |   `-- main.jsx           # React entry point
    |-- .env.example           # Vite API URL example
    |-- package-lock.json      # Locked npm dependency tree
    |-- package.json           # npm scripts and dependencies
    `-- vite.config.js         # Vite and React plugin configuration
```

## Developer setup

### Prerequisites

- Git.
- Python 3.10 or newer.
- Node.js 18 or newer and npm (Node.js 20 LTS is a good development choice).
- PostgreSQL 14 or newer with the pgvector extension installed. The migration creates the `vector` extension; the PostgreSQL server must have the extension package available and support the vector/halfvec operations used by the schema.
- Ollama on the backend host for local answer generation. It is also the default embedding provider. If Cloudflare is used for embeddings, Ollama is still required for the configured local answer model.
- A GitHub account and credentials for the GitHub integration to connect repositories.
- A Cloudflare account and Workers AI API token only if Cloudflare embeddings are selected.

### 1. Clone the repository

```sh
git clone https://github.com/Sumanth-l/AI_Functional_Assistant.git
cd AI_Functional_Assistant
```

### 2. Configure the backend environment

Create and install the Python environment from `backend`.

**Windows PowerShell:**

```powershell
cd backend
py -3.10 -m venv .venv
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

This direct Python invocation works without activating the environment. To activate it instead, run `\.venv\Scripts\Activate.ps1`, then use `python` for the remaining commands. If PowerShell blocks activation, use the direct executable commands above.

**Linux/macOS:**

```sh
cd backend
python3 -m venv .venv
cp .env.example .env
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Edit `backend/.env` locally. Never commit it. Secret values below are placeholders; generate unique development values and use a secret manager in deployed environments.

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy PostgreSQL URL, for example `postgresql+psycopg://<user>:<url-encoded-password>@localhost:5432/ai_functional_assistant` |
| `SECRET_KEY`, `JWT_SECRET_KEY` | Flask signing and JWT signing keys. Set distinct, random values. |
| `JWT_ACCESS_TOKEN_MINUTES` | Access token lifetime in minutes; the example defaults to 720. |
| `FRONTEND_ORIGIN` | Frontend origin allowed by Flask CORS; the example uses `http://localhost:5173`. |
| `FLASK_DEBUG` | Optional local debug mode. Keep disabled outside local development. |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | GitHub application credentials used by the backend authorization flow. |
| `GITHUB_CALLBACK_URL` | OAuth callback URL. Register the same URL with the GitHub application. |
| `GITHUB_TOKEN_ENCRYPTION_KEY` | Fernet key used to encrypt GitHub tokens stored by the backend. Generate it with the command below. |
| `GITHUB_API_VERSION` | GitHub REST API version header. |
| `GITHUB_MAX_*` | Optional repository-size, archive, file-count, file-size, and tree-entry safety limits. See `.env.example` for names and defaults. |
| `RAG_EMBEDDING_PROVIDER` | `ollama` (example default), `cloudflare`, or `openai_compatible`. |
| `RAG_EMBEDDING_MODEL` | Model identifier for the selected provider. |
| `RAG_EMBEDDING_DIMENSIONS`, `RAG_VECTOR_DIMENSIONS` | Embedding and database vector dimensions; current model/schema use 1024. These values must match. |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Required only when `RAG_EMBEDDING_PROVIDER=cloudflare`. Keep the token on the backend. |
| `OLLAMA_BASE_URL` | Ollama server URL; default `http://localhost:11434`. |
| `OLLAMA_CHAT_MODEL` | Local answer-generation model; example default `qwen3:4b`. |
| `RAG_GENERATION_PROVIDER` | Current answer generation provider; set to `ollama`. |
| `VITE_API_BASE_URL` | Frontend API URL, configured separately in `frontend/.env`. |

Other optional retrieval, timeout, batching, rate-limit, and reranker settings are documented by their defaults in `backend/.env.example`. A reranker endpoint is optional; hybrid retrieval can operate without it.

From the repository root, generate a Fernet key without putting it in source control:

```powershell
cd backend
.\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Copy the output into `GITHUB_TOKEN_ENCRYPTION_KEY` in the local backend environment. Do not paste secrets into issues, logs, or this README.

### 3. Create PostgreSQL database and apply migrations

Create a local database using pgAdmin or `psql`:

```sql
CREATE DATABASE ai_functional_assistant;
```

Set `DATABASE_URL` in `backend/.env` to the database and a PostgreSQL role with migration privileges. URL-encode reserved characters in the password. From `backend`, apply the committed Alembic migrations:

```powershell
\.venv\Scripts\python.exe -m flask --app run.py db upgrade
```

```sh
python -m flask --app run.py db upgrade
```

The knowledge-base migration creates the pgvector extension. For an existing database, inspect its revision before upgrading:

```powershell
\.venv\Scripts\python.exe -m flask --app run.py db current
\.venv\Scripts\python.exe -m flask --app run.py db heads
```

Back up an existing database before applying pending migrations. In particular, the 3,072-to-1,024 dimension migration clears incompatible vector values and marks those chunks for re-embedding; it preserves source chunks and metadata. Do not assume an existing database is at the code head or run a downgrade without reviewing its effects.

### 4. Configure embedding and answer providers

#### Default: Ollama embeddings and answers

Install and start Ollama on the machine reachable from Flask, then pull the models used in the example configuration:

```sh
ollama pull qwen3-embedding:0.6b
ollama pull qwen3:4b
ollama list
```

Keep the backend settings aligned with the schema:

```dotenv
OLLAMA_BASE_URL=http://localhost:11434
RAG_EMBEDDING_PROVIDER=ollama
RAG_EMBEDDING_MODEL=qwen3-embedding:0.6b
RAG_EMBEDDING_DIMENSIONS=1024
RAG_VECTOR_DIMENSIONS=1024
RAG_GENERATION_PROVIDER=ollama
OLLAMA_CHAT_MODEL=qwen3:4b
```

On Windows, Ollama normally runs as a background application. If it is not running, start the Ollama app or run `ollama serve` in a separate terminal. Flask must be able to reach the configured URL.

#### Optional: Cloudflare Workers AI embeddings

Obtain a Cloudflare account ID and an API token authorized to run Workers AI inference. In `backend/.env`, select the supported model and supply the credentials:

```dotenv
RAG_EMBEDDING_PROVIDER=cloudflare
RAG_EMBEDDING_MODEL=@cf/qwen/qwen3-embedding-0.6b
RAG_EMBEDDING_DIMENSIONS=1024
RAG_VECTOR_DIMENSIONS=1024
CLOUDFLARE_ACCOUNT_ID=<your-account-id>
CLOUDFLARE_API_TOKEN=<your-workers-ai-token>
RAG_GENERATION_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_CHAT_MODEL=qwen3:4b
```

Cloudflare handles embeddings only; Ollama remains the answer-generation service. The Cloudflare account ID and token are read by Flask and are never sent to the browser.

### 5. Configure and install the frontend

Open a second terminal from the repository root:

```powershell
cd frontend
Copy-Item .env.example .env
npm ci
npm run dev -- --host localhost
```

**Linux/macOS:**

```sh
cd frontend
cp .env.example .env
npm ci
npm run dev -- --host localhost
```

The frontend example points to `http://127.0.0.1:5000/api`. Change `VITE_API_BASE_URL` only if Flask is hosted elsewhere. The value is public API routing configuration, not a secret.

### 6. Start the application

Start Flask in one terminal, from `backend`:

```powershell
.\.venv\Scripts\python.exe run.py
```

```sh
python run.py
```

Start Vite in another terminal using the command above. Open **http://localhost:5173**. Flask listens at **http://127.0.0.1:5000**. Check the backend with `http://127.0.0.1:5000/api/health`.

Register an account, connect GitHub, select a repository, and wait for the commit-scoped processing stages to complete. The ready workspace enables repository questions and the whole-application documentation PDF.

## Database and migration notes

Flask-SQLAlchemy models live in `backend/app/models/`. Flask-Migrate and Alembic configuration are in `backend/app/extensions.py` and `backend/migrations/`. Migrations are applied explicitly; Flask does not automatically change the database at startup.

The important data groups include users and revoked JWT IDs, projects and project memberships, connected repositories, imported source files, code and functional analysis results, processing state, knowledge builds, and knowledge chunks with their vector values. The database enforces repository, project, branch, model, and commit scope in analysis and retrieval queries.

Example commands from `backend`:

```powershell
# Inspect current revision and code heads
.\.venv\Scripts\python.exe -m flask --app run.py db current
.\.venv\Scripts\python.exe -m flask --app run.py db heads

# Apply pending migrations after backing up and reviewing them
.\.venv\Scripts\python.exe -m flask --app run.py db upgrade
```

## Useful API routes

All routes are under `/api`. Except health/info and the GitHub OAuth callback, application routes require the existing authentication and access checks.

| Purpose | Route |
| --- | --- |
| Health | `GET /api/health` |
| Register and sign in | `POST /api/auth/register`, `POST /api/auth/login` |
| Current profile and sign out | `GET /api/auth/me`, `POST /api/auth/logout` |
| Projects and members | `/api/projects` and `/api/projects/<project_id>/members` |
| GitHub connection and repository metadata | `/api/github/connect`, `/api/github/repositories`, `/api/github/repositories/associate`, `/api/github/repositories/metadata` |
| Ingest and inspect source files | `/api/github/repositories/<repository_id>/ingest`, `/api/github/repositories/<repository_id>/files` |
| Code and functional analysis | `/api/github/repositories/<repository_id>/analyze`, `/api/repositories/<repository_id>/functional-analysis` |
| Automated processing status | `/api/repositories/<repository_id>/processing`, `/api/repositories/<repository_id>/processing-status` |
| Knowledge index and repository questions | `/api/repositories/<repository_id>/knowledge-base/build`, `/api/repositories/<repository_id>/knowledge-base/status`, `/api/repositories/<repository_id>/search` |
| Whole-application PDF | `GET /api/repositories/<repository_id>/documentation.pdf` |

The backend route files under `backend/app/routes/` define request details, authorization, and response shapes. Repository IDs are database IDs returned by the app, not GitHub repository IDs.

## Tests and quality checks

Install the development requirements and run the backend tests from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Build the frontend from `frontend`:

```sh
npm run build
```

The backend tests use an isolated SQLite database where possible and mock external provider calls. A local PostgreSQL instance with pgvector, GitHub credentials, and the selected model provider is needed to exercise a complete live repository processing run.

## Logs and troubleshooting

The Flask application and Werkzeug access logs are written to `backend/logs/app.log` and rotated. Tail them in PowerShell:

```powershell
cd backend
Get-Content .\logs\app.log -Tail 50 -Wait
```

- **Frontend reports the API is unavailable:** Confirm Flask is running on the URL in `frontend/.env`, and that `FRONTEND_ORIGIN` matches the browser origin.
- **PostgreSQL connection fails:** Check `DATABASE_URL`, the PostgreSQL service, role permissions, and database name. Do not share the password in logs or support messages.
- **Migration reports a missing vector extension:** Install pgvector for the PostgreSQL server, then rerun the reviewed migration command.
- **Ollama model is unavailable:** Start Ollama, check `ollama list`, and confirm `OLLAMA_BASE_URL` and model names match the backend configuration.
- **Cloudflare embedding requests fail:** Confirm the provider, exact supported model, 1,024 dimensions, account ID, token permissions, and network access. Never put the token in frontend configuration.
- **Processing is incomplete:** Open the repository processing dashboard and inspect the failed stage and backend log. Retry the failed stage only after addressing its error.
- **An answer reports insufficient evidence:** Confirm the selected repository/commit finished processing and the relevant source files were ingested, analyzed, and included in the completed knowledge index.

## Security and evidence boundaries

- Keep `.env`, JWT secrets, GitHub credentials, Cloudflare tokens, and private keys out of version control. The repository ignores local `.env` files and PEM files.
- GitHub and Cloudflare credentials stay in the backend. GitHub tokens stored by the application are encrypted with `GITHUB_TOKEN_ENCRYPTION_KEY`.
- Repository code is treated as data for parsing and retrieval; it is not executed.
- Answers, workflow findings, and PDF documentation are limited to analysis and source evidence for the selected repository commit. Unsupported or unverified details are not represented as confirmed application behavior.
- Ollama answer generation is local to the configured Ollama host. Cloudflare receives text for embedding only when Cloudflare is selected; consider your organization's source-code handling policy before enabling a hosted provider.
