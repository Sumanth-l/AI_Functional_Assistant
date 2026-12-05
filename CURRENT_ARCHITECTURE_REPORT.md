# AI Functional Assistant — Current Architecture Report

**Inspection date:** 4 December 2026  
**Scope:** Source tree, frontend, Flask backend, ORM models, migration graph, and the non-secret settings in `backend/.env`. No source, environment, database, or application data was changed. No live database query or provider API request was made.

## Evidence and verification labels

- **Implemented and verified** means the behavior is present in the inspected source and its call path is visible.
- **Configured, runtime not verified** means a local setting is present, but this inspection did not contact the service to prove that it is currently reachable.
- **Partially implemented** means core code exists but an exposed workflow or required integration is absent or incomplete.
- **Not verified** means the inspected repository alone cannot establish the fact.

Line references below point to the inspected source in this workspace. Configuration values shown are non-secret. No credential values are reproduced.

## 1. Project overview

### What it does

AI Functional Assistant connects a user-authorized GitHub repository to a React workspace. It stores a branch-and-commit snapshot, analyzes source files and functional evidence, builds a searchable knowledge base, and answers repository questions with supporting source evidence. A ready repository can also produce an application-level PDF report.

### Business perspective

The product is intended to help people understand an unfamiliar or changing codebase without first manually tracing every file. Its user-facing outcomes are repository preparation, source-backed answers, and a downloadable project document. Product managers, analysts, developers, and other repository stakeholders are reasonable intended audiences, but the code does not define a formal target-user taxonomy; that audience description is an **architectural interpretation**, not a stored product requirement.

### Overall approach

The system uses a **single-page React frontend and a modular Flask API**, with SQLAlchemy and PostgreSQL for application and analysis data. Repository preparation is a persisted, commit-scoped pipeline. Question answering uses retrieval-augmented generation (RAG): it selects relevant repository evidence first, then asks a separate local language model to explain that evidence. GitHub access, embeddings, answer generation, and PDF rendering are separate integrations/services.

## 2. High-level architecture

```mermaid
flowchart LR
  U[User] --> FE[React + Vite workspace]
  FE -->|Axios JSON / bearer JWT| API[Flask API]
  API --> AUTH[JWT and access-control checks]
  API --> DB[(PostgreSQL + pgvector)]
  API --> GH[GitHub OAuth + REST API]
  API --> PROC[Repository processing workers]
  PROC --> GH
  PROC --> ANALYZE[Static and functional analysis]
  PROC --> EMB[Cloudflare Workers AI embeddings]
  ANALYZE --> DB
  EMB --> DB
  API --> RET[RAG retrieval and context reconstruction]
  RET --> DB
  RET -->|answer request| OLL[Ollama qwen3:4b]
  API --> PDF[ReportLab PDF renderer]
  PDF --> DB
  API --> FE
```

The Flask application is constructed in `backend/app/__init__.py:34-107`; API blueprints are mounted in `backend/app/routes/__init__.py:12-20`. The frontend entry is `frontend/src/main.jsx:1-12`; route composition is `frontend/src/App.jsx:19-37`.

| Component | Responsibility | Current evidence |
|---|---|---|
| React workspace | Sign-in, project/repository selection, progress, repository questions, evidence display, PDF download | `frontend/src/App.jsx`, `frontend/src/pages/GitHubIntegration.jsx`, `frontend/src/components/RepositoryProcessingDashboard.jsx` |
| Axios API service | Base URL, bearer token, common timeout, unauthorized-session handling, friendly network errors | `frontend/src/services/api.js:1-48` |
| Flask API | JWT-protected HTTP endpoints and orchestration of service/model calls | `backend/app/__init__.py`, `backend/app/routes/` |
| PostgreSQL | User/project/repository records, analysis results, processing status, source chunks and vectors | `backend/app/models/` and `backend/migrations/versions/` |
| GitHub | OAuth user authorization and GitHub REST API reads | `backend/app/services/github_service.py:74-152,190-380` |
| Processing workers | Sequential, resumable work for one repository snapshot | `backend/app/services/repository_processing_service.py:22-35,325-437` |
| Embeddings | Cloudflare Workers AI in the current local environment; Ollama and OpenAI-compatible adapters remain in code | `backend/app/config.py:34-45`, `backend/app/services/embedding_service.py:436-556` |
| Answer LLM | Local Ollama chat model, independent of embedding provider | `backend/app/config.py:45-47,79`, `backend/app/services/answer_generation_service.py:336-` |
| Dependency graph | Temporary in-memory, evidence-backed directed graph built from analysis records | `backend/app/services/dependency_graph_service.py:169-395` |
| PDF | ReportLab generates an application-level document from stored analysis records | `backend/app/services/documentation_service.py:239-` |

## 3. Frontend architecture

### Framework and entry points

- React 18, Vite 6, React Router 6, Axios, and `lucide-react` are declared in `frontend/package.json:1-21`.
- `frontend/src/main.jsx:1-12` mounts `App` under `React.StrictMode` and `BrowserRouter`.
- `frontend/src/App.jsx:1-37` provides guest-only `/login` and `/register` routes and protected workspace routes. `/` and `/integrations/github` render `GitHubIntegration`; `/projects`, project creation/details, and a repository route are also registered. `RepositoryDetails.jsx` currently redirects to `/integrations/github`, so it is not a separate repository detail experience.
- `Dashboard.jsx` and `BackendStatus.jsx` exist, but `Dashboard` is not mounted in the inspected `App.jsx` route tree. They appear unused by the current route composition.

### Pages and major components

| File | Responsibility |
|---|---|
| `frontend/src/pages/Login.jsx` | Collect credentials and call `AuthContext.login`. |
| `frontend/src/pages/Register.jsx` | Validate registration fields in the browser and call the registration API. |
| `frontend/src/pages/GitHubIntegration.jsx` | GitHub connection, repository browsing/filtering, manual URL parsing, metadata association, processing start, repository switching. |
| `frontend/src/pages/Projects.jsx`, `CreateProject.jsx`, `ProjectDetails.jsx` | Project CRUD and membership UI. |
| `frontend/src/components/WorkspaceShell.jsx` | Shared workspace navigation/profile shell. |
| `frontend/src/components/ProjectMembers.jsx` | Project-member management. |
| `frontend/src/components/RepositoryProcessingDashboard.jsx` | Displays persisted processing stages, retries a failed run, enables Q&A when ready, and downloads the PDF. |
| `frontend/src/components/RepositoryIngestionPanel.jsx` | Ingestion progress and imported-file browsing. |
| `frontend/src/components/RepositoryAnalysisPanel.jsx` | Technical modules/entities and analysis state. |
| `frontend/src/components/RepositoryFunctionalAnalysisPanel.jsx` | Functional features, rules, roles, workflows, and source evidence. |
| `frontend/src/components/RepositoryKnowledgeBasePanel.jsx` | Knowledge-base status and lower-level search/build controls. |

The repository dashboard defines five visible stages and polls `/processing-status`; it only renders the Ask AI/documentation actions when `status === 'ready'` and `ready_for_questions` is true (`RepositoryProcessingDashboard.jsx:5-13,72-73,139-`).

### State, API, and error handling

There is no Redux store in the declared frontend dependencies. Components use React state/effects and `AuthContext` (`frontend/src/context/AuthContext.jsx:8-77`). `api.js` uses `sessionStorage` for the access JWT via `tokenStorage.js`, attaches it as `Authorization: Bearer ...`, clears it after recognized 401 responses, and maps network/API failures to user-facing messages (`frontend/src/services/api.js:1-48`). The API base URL defaults to `http://127.0.0.1:5000/api` and can be overridden by `VITE_API_BASE_URL`.

`githubService.js` and `projectService.js` are the frontend service layers. `searchRepositoryKnowledge` increases the HTTP timeout to five minutes; PDF download expects a blob and triggers a browser download (`frontend/src/services/githubService.js`).

### Main UI flows

- **Authentication:** `AuthProvider` restores the saved token via `/auth/me`, stores a JWT after login, and clears local state on logout or unauthorized events. No refresh-token flow exists for the application JWT.
- **Repository selection:** `GitHubIntegration` browses repositories, validates pasted `https://github.com/{owner}/{repo}` URLs, associates metadata, and starts processing. Its URL parser is a convenience; the backend repeats validation and verifies repository access.
- **Q&A:** the processing dashboard submits the question and displays answer text plus collapsible supporting source excerpts. The citation/evidence objects are returned independently of the prose.
- **PDF:** the ready dashboard calls `/documentation.pdf`, receives a blob, and downloads it. No separate documentation navigation item or Word document download is present in the inspected implementation.

## 4. Backend architecture

### Framework and initialization

The backend is Python 3.10-compatible Flask, Flask-CORS, Flask-SQLAlchemy, Flask-Migrate/Alembic, Flask-JWT-Extended, psycopg 3, `requests`, `cryptography`, `tree-sitter-language-pack`, and ReportLab (`backend/requirements.txt:1-10`). `backend/run.py` is the launcher. `create_app` loads configuration, initializes rotating file and console logs, configures CORS, SQLAlchemy, Alembic, JWT callbacks, common error handlers, and the `/api` blueprint (`backend/app/__init__.py:34-` and `:74-`).

### Route organization

| URL group | Important routes | Source |
|---|---|---|
| `/api/health` | `GET /health`, `GET /info` | `routes/health.py:6-` |
| `/api/auth` | `POST /register`, `POST /login`, `GET /me`, `POST /logout` | `routes/auth_routes.py:23-` |
| `/api/projects` | create/list/get/update/delete projects; add/list/remove members | `routes/project_routes.py:86-260` |
| `/api/github` | OAuth connect/callback/status; repository and branch discovery; associate metadata; ingestion/files; technical analysis/modules/entities; disconnect | `routes/github_routes.py:111-636` |
| `/api/repositories` | functional analysis, features, rules, workflows, roles | `routes/functional_routes.py:30-119` |
| `/api/repositories` | knowledge-base build/status/statistics and question search | `routes/knowledge_routes.py:27-` |
| `/api/repositories` | processing start and status | `routes/processing_routes.py:39-` |
| `/api/repositories` | application documentation PDF | `routes/documentation_routes.py:18-` |

Most application and repository endpoints use `@jwt_required()`. Repository checks are centralized in `github_routes._repository_for_actor`: an unassigned personal repository is visible only to its connected user; a project repository requires project membership, and mutation/processing operations generally require an admin membership (`github_routes.py`, helper near the repository endpoints). Registration/login, GitHub OAuth callback, and health/info have distinct public access behavior.

### Services and responsibility boundaries

- `auth_service.py`: registration validation and email normalization.
- `github_service.py`: OAuth state, authorization-code exchange, encrypted token persistence, token refresh, GitHub REST requests, repository metadata and Git Trees/Blob access.
- `repository_ingestion_service.py`: commit-pinned source-file fetch, exclusion/filtering, bounded storage and progress state.
- `repository_analysis_service.py`: parse source text without importing/executing it; detect language/technology, code entities and modules.
- `functional_analysis_service.py` plus `feature_analysis_service.py`, `business_rule_service.py`, `role_analysis_service.py`, `workflow_analysis_service.py`, `module_relationship_service.py`, `application_overview_service.py`, `typescript_integration_service.py`, and `prisma_schema_service.py`: infer structured product/technical evidence from source, attach file/line references, and persist analysis records.
- `repository_processing_service.py`: ordering, persistent status, single-worker lease and resume coordination.
- `chunking_service.py`, `embedding_service.py`, `knowledge_base_service.py`: evidence chunk creation, vector generation, storage and resumable build.
- `query_understanding_service.py`, `keyword_search_service.py`, `vector_search_service.py`, `hybrid_retrieval_service.py`, `reranking_service.py`, `context_reconstruction_service.py`: question analysis and evidence selection.
- `answer_generation_service.py`: bounded prompt, structured Ollama response, point-level support checks, Markdown rendering and safe error mapping.
- `dependency_graph_service.py`: commit-scoped in-memory graph and BFS/DFS helpers.
- `documentation_service.py`: ReportLab layout and diagrams from saved analysis.

### Background work and reliability

Ingestion, technical analysis, functional analysis, knowledge-base indexing, and the orchestrator use Python daemon threads rather than a separate queue/broker. The orchestration persists a `RepositoryProcessingRun`, a lease/token, per-stage statuses and metrics; it executes `metadata → ingestion → code_analysis → functional_analysis → knowledge_base`, only advancing after the prior stage completes. A failed run can resume from its failed stage. See `repository_processing_service.py:22-35,87-104,325-437`; individual workers live in the corresponding service modules.

This makes a single-process/local deployment convenient and resumable after lease expiry, but it is not a distributed task system. Worker state, locking and execution are partly process-local; multi-worker horizontal deployment would need a shared task queue/worker design and stronger cross-process coordination.

## 5. Complete RAG architecture

### Current non-secret configuration

The inspected `backend/.env` has these values/settings present; this proves configuration is present in the workspace, **not** that an external service is currently reachable:

| Setting | Current local value/status | Verification |
|---|---|---|
| Embedding provider | `cloudflare` | Configured; API not called during this report. |
| Embedding model | `@cf/qwen/qwen3-embedding-0.6b` | Configured. |
| Embedding/vector dimensions | `1024` / `1024` | Configured; source model is fixed at 1024 and migration head defines 1024. Live DB column was not queried. |
| Embedding credentials | Cloudflare account ID and token are present | Values intentionally not disclosed; API not tested here. |
| Answer generation | `ollama`, model `qwen3:4b` | Configured; Ollama availability not checked during this report. |
| Database | PostgreSQL, database name `neondb` in the local URL | URL/host/user/password not reproduced; no DB connection was made. |
| Reranker endpoint | Not set in `backend/.env` | Reranker is optional; current code falls back to RRF ordering. |

Source defaults and environment mappings are in `backend/app/config.py:9-80`. The migration files have code head `d870c4f29a61` (read-only `flask db heads`); this is **not** proof that a live database has applied that revision. The earlier 3072-dimension Gemini migration remains in history, but the current adapter/config is Cloudflare 1024. The later `d870c4f29a61` migration changes the active vector layout to `vector(1024)` and an HNSW expression index over `halfvec(1024)`; see `migrations/versions/d870c4f29a61_use_ollama_embedding_dimensions.py:12-71`. Its filename says Ollama, but 1024 is also the current Cloudflare model dimension.

### Repository indexing

1. **Authorization and metadata:** the frontend gets a GitHub OAuth authorization URL. The server validates one-time state, exchanges the code, fetches the GitHub account, and encrypts the token before saving a `GitHubConnection`. Repository association verifies the authenticated GitHub account can read the repository and fetches branch/commit metadata (`github_service.py:74-170,427-438`; `github_routes.py:111-` and `:272-` ).
2. **Commit-pinned ingestion:** the worker obtains the selected branch tip, asks GitHub for the recursive Git tree, then fetches content by blob SHA. It avoids re-downloading a blob when its stored SHA is unchanged. Imported files are scoped by repository, branch and commit (`repository_ingestion_service.py:148-` and `models/github.py:176-229`).
3. **Filtering:** supported source/text types include JS/JSX, TS/TSX, Python, Java, HTML, CSS, JSON, Markdown, SQL, YAML and Prisma. It excludes common build/virtual-environment/tool directories (including `.agents`, `.claude`, `.cursor`, `.devin`), `.env` and secret-like files/content, binaries, generated/minified bundles, unsupported extensions, overlarge files/repositories and unsafe tree entries. Limits are configurable (`config.py:16-33`; `repository_ingestion_service.py:22-96`). The file ingestion does not execute repository code.
4. **Static analysis:** Python is parsed with `ast`; supported JS/TS and other parsers use Tree-sitter; Prisma is sent to the Prisma schema parser. Parse failures are recorded per file. Static entity extraction includes functions/methods/classes/imports/exports, routes, React components, authentication references and ORM models where recognized (`repository_analysis_service.py:20-`, `:338-`; `prisma_schema_service.py:175-`).
5. **Functional analysis:** features, roles, business rules, module relationships, application overview and workflow records are derived from source and code entities. Evidence paths and line ranges are kept; workflow analysis explicitly marks incomplete traces rather than claiming unobserved steps.
6. **Chunking:** `build_chunk_candidates` creates source chunks and functional-evidence chunks with path, type, entity, module, line range, content hash, parent links, and metadata (`chunking_service.py:132-318`). Chunk size/overlap and embedding input/batch limits are configured. Secret-like content is also excluded at chunk boundaries.
7. **Embeddings and persistence:** `knowledge_base_service.py:76-` saves chunk rows, preserves unchanged completed rows, then batches pending chunk texts and maps vectors in request order. The configured Cloudflare adapter sends text arrays to the Workers AI account endpoint with bearer authorization, validates vector count/1024 finite dimensions, and records safe request timing/errors (`embedding_service.py:334-435,478-556`). Ollama `/api/embed` and OpenAI-compatible adapters remain available in source. Vectors and chunk content/metadata are stored in `repository_knowledge_chunks`; embedding model and dimensions are recorded to prevent mixing.
8. **Indexing:** PostgreSQL stores the vector in pgvector. Migration `d870c4f29a61` creates a cosine HNSW index over `embedding::halfvec(1024)` and a GIN full-text index on `to_tsvector('simple', search_text)`; migration code is inspected but the live database schema/index were not queried.

```mermaid
flowchart TD
  A[Connect GitHub OAuth] --> B[Validate repository and save branch/commit metadata]
  B --> C[Persist processing run for repository + commit]
  C --> D[GitHub recursive tree]
  D --> E[Filter paths, file types, secrets, and size limits]
  E --> F[Fetch changed blobs and store imported files]
  F --> G[Static analysis: languages, technologies, modules, code entities]
  G --> H[Functional analysis: features, rules, roles, workflows, evidence]
  H --> I[Build hierarchical source and functional chunks]
  I --> J[Batch Cloudflare embeddings, validate 1024 values]
  J --> K[(PostgreSQL chunks + pgvector + indexes)]
  C -. persisted stage state / retry .-> C
```

### Question answering

1. The authenticated frontend posts the question to `POST /api/repositories/{id}/search`.
2. The route checks repository membership/ownership and admin-independent read permission; it requires the latest processing run to be `ready`, a completed build using the currently configured model/dimensions, and no incomplete or cross-model chunk records (`knowledge_routes.py:94-`).
3. `understand_query` classifies intent and adds at most one bounded query expansion (for authentication, workflows, permissions, rules, etc.). Module-inventory questions use exact commit-scoped analysis records in `module_inventory_service.py`, bypassing embedding search.
4. **Keyword search:** PostgreSQL `to_tsvector('simple', search_text)`/`to_tsquery` returns candidates using the GIN index; source quality, intent, path and exact-term scores adjust ranking (`keyword_search_service.py:9-`). SQLite has a test fallback.
5. **Semantic search:** `embed_texts(..., input_type='query')` produces query vectors through configured Cloudflare Workers AI. `dense_search` filters to exact repository, branch, commit and embedding model, and orders by pgvector cosine distance (`vector_search_service.py:31-`).
6. **Hybrid ranking:** each dense and keyword ranked list enters Reciprocal Rank Fusion; near-duplicate documentation is collapsed while code chunks remain distinct (`hybrid_retrieval_service.py:19-`). Missing/unconfigured/failed query embedding does not run dense search; keyword search still runs and response mode becomes `keyword_only` with a warning. This fallback is retrieval-only; the search route still rejects an index with incomplete/stale stored embeddings.
7. Optional reranking uses an external configured endpoint if `RAG_RERANK_BASE_URL` exists. The current local environment has no endpoint configured, so the code sorts by RRF and returns a warning (`reranking_service.py:7-56`).
8. `reconstruct_context` filters to the selected build scope, preserves direct ranking, can add matching complementary/sibling/parent/module evidence, and enforces configured chunk/token limits (`context_reconstruction_service.py:57-` and `:93-`).
9. `answer_generation_service.generate_grounded_answer` includes evidence text and source references in the bounded prompt, requests JSON `{overview, sections, limitations}` from Ollama, validates/filters each point against evidence, preserves structure as Markdown, removes citations/paths from prose, and returns a user-facing string. Retrieved source records remain separate in the API response (`answer_generation_service.py:149-`, `:212-`, `:249-`, `:283-`, `:336-`).
10. The API returns answer, retrieval status/metadata, and supporting evidence. The frontend shows the answer and keeps source excerpts in a separate expandable area.

```mermaid
sequenceDiagram
  participant UI as React workspace
  participant API as Flask /search
  participant Q as Query understanding
  participant CF as Cloudflare embeddings
  participant DB as PostgreSQL + pgvector
  participant R as RRF/context/re-ranker
  participant L as Ollama qwen3:4b
  UI->>API: question + JWT
  API->>API: access and ready/index completeness checks
  API->>Q: classify intent and expand query
  Q-->>API: original + bounded query variant
  API->>CF: embed query variants
  CF-->>API: 1024-dimensional vectors
  API->>DB: keyword full-text and cosine vector searches
  DB-->>R: ranked candidates
  R->>R: RRF, optional rerank, scope filtering, context reconstruction
  R->>L: bounded evidence prompt + structured-output schema
  L-->>R: JSON answer structure
  R->>R: point support validation and Markdown rendering
  R-->>API: answer and evidence separately
  API-->>UI: JSON response
```

**Important runtime status:** the environment file confirms Cloudflare credentials are present, and Cloudflare is selected in configuration. This report did not send an embedding request, inspect live Ollama process/model availability, or verify live PostgreSQL migration/index state. Those runtime states are therefore **configured but not verified here**.

## 6. Database architecture

### Database and vector storage

The local `backend/.env` configures PostgreSQL database `neondb`; SQLAlchemy normalizes PostgreSQL URLs to the psycopg 3 driver (`config.py:11-19`). The ORM supplies SQLite JSON-vector behavior for tests, while PostgreSQL uses native `VECTOR(dimensions)` through `EmbeddingVector` (`models/github.py:13-48`). Current source vector dimension is 1024. `RepositoryKnowledgeChunk.embedding` is declared with `EmbeddingVector(1024)` (`models/github.py:637-`).

### Important tables and fields

| Table / model | Important fields and purpose |
|---|---|
| `users` / `User` | `id`, `full_name`, unique `email`, `password_hash`, timestamps, `is_active`. Password methods use Werkzeug hash/check. (`models/user.py:12-`) |
| `token_blocklist` | Unique JWT `jti`, created time; used to revoke logged-out access tokens. (`models/token_blocklist.py:6-`) |
| `projects` / `Project` | `name`, `description`, optional `repository_url`, `created_by`, timestamps. (`models/project.py:10-`) |
| `project_members` / `ProjectMember` | project/user FKs, `role` (`admin` or `member`), assignment time; unique project/user. (`models/project.py:51-`) |
| `github_connections` | one per user; GitHub ID/login/avatar, encrypted access/refresh tokens, expiration/status/timestamps. (`models/github.py:55-72`) |
| `github_oauth_states` | hashed OAuth state, user FK, create/expiry times; one-time validation. (`models/github.py:74-84`) |
| `repository_imports` | optional project FK, connected owner user, GitHub owner/repository ID/name/URL, selected/default branch, latest/imported commit, visibility, import/ingestion status, counts/bytes/errors/timestamps. (`models/github.py:86-173`) |
| `imported_repository_files` | repository/project FKs, path/name/extension/language, SHA values, byte count, text content, branch/commit, import/update times. Unique repository/branch/commit/path. (`models/github.py:176-229`) |
| `repository_analyses` | one per repository/commit: branch/status/progress, file counts, language counts, detected technologies, per-file results/error/times. (`models/github.py:231-274`) |
| `repository_modules` | analysis/repository/project/commit, `module_key`, display name, supporting file list. (`models/github.py:276-299`) |
| `code_entities` | analysis/repository/project/commit, file/type/name/line span, JSON metadata and optional module FK. (`models/github.py:301-331`) |
| `functional_analyses` | repository/project/technical-analysis FKs, commit/branch/version/status, purpose/domain, overview/role JSON, counts and progress/error. (`models/github.py:333-386`) |
| `functional_features` | analysis/repository/project/commit/module; name/key/description, user actions, UI/API/service/model/validation references, evidence/status/confidence. (`models/github.py:388-425`) |
| `business_rules` | analysis/repository/project/commit/module; key/name/description/type/evidence status/confidence/evidence. (`models/github.py:427-458`) |
| `functional_user_roles` | analysis/repository/project/commit, role/description/permissions/evidence/status. (`models/github.py:460-486`) |
| `functional_workflows` | analysis/repository/project/commit/module, key/name/description/trigger/evidence status. (`models/github.py:488-518`) |
| `functional_workflow_steps` | workflow/repository/project/commit, ordered actor/system actions, optional API endpoint, evidence. (`models/github.py:520-542`) |
| `functional_module_relationships` | analysis/repository/project/commit, source/target module IDs, relationship type and evidence. (`models/github.py:544-571`) |
| `repository_processing_runs` | unique repository/commit pipeline state, stage JSON, error/failure stage, worker token/lease and times. (`models/processing.py:10-`) |
| `knowledge_base_builds` | repository/project/user and technical/functional analysis IDs, branch/commit/version, model/dimensions, build progress/counts/error and worker lease. (`models/github.py:573-621`) |
| `repository_knowledge_chunks` | build/repository/project/commit, branch/path/type/entity/module/parent, line range, hash, embedding model/status/vector, original/search content, metadata/times. (`models/github.py:637-`) |
| `embedding_request_events` | provider/model/item/token counts and timestamp; operational usage counts, no credentials. (`models/github.py:623-635`) |

There are **no conversation, chat-session, or message tables** in the inspected ORM. Repository questions are handled per request and the frontend holds the displayed result in component state; persistent conversation history is not implemented by these models.

### Relationships, constraints, and indexes

Verified relationships include user-to-project creator, user-to-project membership, user-to-GitHub connection/state, optional one-to-one project-to-repository import, repository-to-imported files, repository analysis-to-modules/entities, functional analysis-to-features/rules/roles/workflows/module relationships, workflow-to-ordered steps, knowledge build-to-chunks, and a self-reference from a chunk to its parent. Deletion behavior uses a mix of cascade, `SET NULL`, and `RESTRICT` foreign keys; exact constraints are in the model/migration definitions.

Important uniqueness/check rules include unique normalized user email, project/user membership, repository analysis per repository/commit, functional analysis version per repository/commit, unique imported file per repository/branch/commit/path, unique knowledge build version per repository/commit/model, unique chunk content hash per repository/branch/commit/model, valid status checks, and indexes for project/commit and retrieval scope. PostgreSQL migrations add a GIN full-text index and HNSW cosine vector expression index. The index is schema code evidence; live index existence was not checked.

```mermaid
erDiagram
  USERS ||--o{ PROJECTS : creates
  USERS ||--o{ PROJECT_MEMBERS : joins
  PROJECTS ||--o{ PROJECT_MEMBERS : has
  USERS ||--o| GITHUB_CONNECTIONS : connects
  USERS ||--o{ GITHUB_OAUTH_STATES : authorizes
  USERS ||--o{ REPOSITORY_IMPORTS : owns_unassigned
  PROJECTS ||--o| REPOSITORY_IMPORTS : uses
  REPOSITORY_IMPORTS ||--o{ IMPORTED_REPOSITORY_FILES : snapshots
  REPOSITORY_IMPORTS ||--o{ REPOSITORY_ANALYSES : analyzes
  REPOSITORY_ANALYSES ||--o{ REPOSITORY_MODULES : identifies
  REPOSITORY_ANALYSES ||--o{ CODE_ENTITIES : extracts
  REPOSITORY_ANALYSES ||--o{ FUNCTIONAL_ANALYSES : informs
  FUNCTIONAL_ANALYSES ||--o{ FUNCTIONAL_FEATURES : describes
  FUNCTIONAL_ANALYSES ||--o{ BUSINESS_RULES : records
  FUNCTIONAL_ANALYSES ||--o{ FUNCTIONAL_USER_ROLES : records
  FUNCTIONAL_ANALYSES ||--o{ FUNCTIONAL_WORKFLOWS : traces
  FUNCTIONAL_WORKFLOWS ||--o{ FUNCTIONAL_WORKFLOW_STEPS : orders
  FUNCTIONAL_ANALYSES ||--o{ FUNCTIONAL_MODULE_RELATIONSHIPS : connects
  REPOSITORY_IMPORTS ||--o{ REPOSITORY_PROCESSING_RUNS : processes
  REPOSITORY_IMPORTS ||--o{ KNOWLEDGE_BASE_BUILDS : indexes
  KNOWLEDGE_BASE_BUILDS ||--o{ REPOSITORY_KNOWLEDGE_CHUNKS : contains
  REPOSITORY_KNOWLEDGE_CHUNKS ||--o{ REPOSITORY_KNOWLEDGE_CHUNKS : parent_of
```

### Migration status

The migration graph has a code head `d870c4f29a61` (`flask --app run.py db heads`, read-only). It descends from the merge revision `f6b91d03c527`; that merges the Gemini-dimension and processing-run branches, followed by the rate-limit and 1024-dimension revisions. This inspection did not run `db current`, so the migration revision applied to the configured Neon database is **not verified**.

## 7. Dependency graph and code analysis

### Analysis records and graph shape

`repository_analysis_service.py` creates `RepositoryAnalysis`, `RepositoryModule`, and `CodeEntity` records per repository/commit. Functional analysis adds source-backed features, workflow steps, module relationships, roles and rules. The dependency graph builder consumes these scoped records and creates in-memory node maps, forward/reverse adjacency lists, edge lists, and unresolved-target records (`dependency_graph_service.py:169-395`).

Nodes represent code entities, modules, routes, files, features, workflows/steps and other resolved component records. Each carries an identifier, type, name, file/line evidence when available, and repository/project/commit scope. Edges are directed and retain relationship type, supporting evidence and verification status. Supported edges include module relationships/imports, module-feature membership, feature routes, frontend API calls, router mounts, route-to-controller dispatch, controller-to-service calls, service-to-database operation/model, file-to-module membership, module/workflow membership, workflow steps/routes, and step ordering.

### BFS and DFS status

- `traverse_dependency_graph` is a queue-based breadth-first traversal with forward/reverse direction, visited set, depth/result bounds, and evidence-bearing paths (`dependency_graph_service.py:398-`); focused tests exist in `backend/tests/test_dependency_graph_bfs.py`.
- `traverse_dependency_graph_dfs` is a stack-based depth-first traversal with the corresponding scope/edge filters and limits (`dependency_graph_service.py:490-`); focused tests exist in `backend/tests/test_dependency_graph_dfs.py`.
- Both are **implemented as service functions**, but `rg` call-site inspection found no route or production service that invokes either traversal. No database graph table, impact-analysis API route, or impact-analysis UI is present.
- The graph is built in `documentation_routes.py` for the PDF renderer. The graph passed to the document service supports an architecture/dependency diagram. It is not persisted and is rebuilt from selected commit analysis records.

Therefore, impact analysis is **partially implemented**: graph construction and traversal primitives exist, but users cannot request a production impact report through a dedicated endpoint/workflow. Missing or unresolved edges are recorded by the builder rather than invented. Precision depends on what static and functional analysis has extracted; dynamic reflection, runtime wiring and unsupported language patterns can remain invisible.

## 8. GitHub integration

### Actual authentication mechanism

Although some frontend text refers to a “GitHub App,” the inspected backend implements **GitHub OAuth authorization-code flow for a user account**, not a GitHub App installation-token flow. Evidence: `github_service.py:74-92` constructs a GitHub OAuth authorization URL; `:121-148` exchanges the code at GitHub’s OAuth token endpoint; GitHub API calls use the resulting bearer user token (`:190-272`). No installation ID or App private-key JWT flow was found.

### Access, repository selection, and source fetch

OAuth state is randomly generated, stored hashed, expires after ten minutes and is consumed once (`github_service.py:94-119`). Tokens are encrypted via Fernet before database persistence, and refresh tokens are used when present and near expiry (`github_service.py:53-72,150-170,200-245`). The frontend lists repositories and branches via `/user/repos` and branch endpoints; backend requests use the GitHub API version setting and bounded timeouts. Private-repository access is limited to repositories visible to the authorized GitHub account and requested OAuth permissions; exact granted scopes were not verified in this inspection.

Selection accepts a listed repository or a valid GitHub URL; backend validation fetches repository metadata and the default branch commit. The selected branch/commit is copied into internal repository metadata. Active ingestion uses recursive Git Trees and blob APIs, not archive execution. Webhook-based synchronization was not found; updating a branch requires the application to run ingestion/processing again.

```mermaid
sequenceDiagram
  participant User
  participant React
  participant Flask
  participant GH as GitHub OAuth/API
  participant DB as PostgreSQL
  User->>React: Connect GitHub
  React->>Flask: GET /api/github/connect (JWT)
  Flask->>DB: Store hash of one-time OAuth state
  Flask-->>React: GitHub authorization URL
  React->>GH: User authorizes access
  GH->>Flask: OAuth callback with state + code
  Flask->>DB: Consume state; save encrypted token
  React->>Flask: GET repository list / POST associate
  Flask->>GH: Verify repository, branch and commit
  Flask->>DB: Store repository metadata
  Flask-->>React: Connected repository metadata
```

## 9. End-to-end application workflows

### 9.1 User registration and login

`Register.jsx` calls `authService.registerUser` → `POST /api/auth/register` → `validate_registration` and `normalize_email` → `User.set_password` (Werkzeug password hash) → `users`. The backend returns a public profile and does not return a JWT in the registration response (`auth_routes.py:23-50`). Login calls `POST /api/auth/login`, checks email, active status and password hash, then creates an access JWT. `AuthContext` stores it in session storage and restores the profile with `/auth/me`. Logout posts `/auth/logout`, which stores the current JWT `jti` in `token_blocklist` (`auth_routes.py:53-101`).

**Limit:** only an access JWT is implemented for app login. It expires according to `JWT_ACCESS_TOKEN_MINUTES` (source default 720 minutes). There is no application `/auth/refresh` route or application refresh-token model. GitHub token refresh is separate.

### 9.2 GitHub account connection

`GitHubIntegration.handleConnect` calls `beginGitHubConnection` → `/api/github/connect` → creates one-time state → browser redirects to GitHub OAuth → callback verifies state, exchanges code, fetches account, encrypts and saves token → frontend receives a status redirect. Errors are mapped to connection status messages. Callback query parameters are removed from Werkzeug logs by a filter in `app/__init__.py:18-31`.

### 9.3 Repository selection and association

Frontend lists user repositories through GitHub service; it can parse a pasted URL locally. `/api/github/repositories/associate` repeats URL validation, checks project admin if a project was supplied, verifies access through GitHub, retrieves metadata/default branch/latest commit, then updates or creates `RepositoryImport`. `project_id` is nullable, so personal repository processing does not inherently require a project (`github_routes.py:272-365`).

### 9.4 Repository processing/indexing

The UI calls `/api/repositories/{id}/processing` after association and polls `/processing-status`. `create_or_resume_processing` creates/resumes one run per repository/commit. The worker validates metadata, pins imported commit, ingests files, performs code analysis, performs functional analysis, and creates/resumes the embedding build in sequence. Only when the knowledge index passes readiness checks does it mark the run `ready`. Failed stages are persisted; retry resets the failed and subsequent stages while retaining completed prior stages (`repository_processing_service.py:325-437`).

### 9.5 Asking a repository question

Ready dashboard → Axios search → JWT and repository access/readiness checks → query understanding → keyword and semantic retrieval → RRF and optional reranking → context reconstruction → Ollama structured answer → evidence validation → answer plus evidence returned to UI. Q&A is gated on current commit, configured embedding model/dimension, build completion, and all required embeddings. Search mode can fall back to keyword-only if query embedding fails, but incomplete stored index state blocks search first.

### 9.6 Dependency/impact analysis

Analysis records → `build_dependency_graph` → optional BFS/DFS service functions. No endpoint/UI invokes a traversal, so a user-facing change-impact workflow is **not implemented**. PDF graph visualization is currently the production call path for graph construction.

### 9.7 Application documentation PDF

Ready dashboard → `GET /api/repositories/{id}/documentation.pdf` → access/ready gate → load technical and functional records for the exact commit → construct graph → `generate_project_documentation` → ReportLab bytes returned by Flask `send_file` (`documentation_routes.py:18-` and `documentation_service.py:239-`). The PDF includes only sections supported by available analysis, with evidence gaps called out. There is no DOCX route in the inspected API.

## 10. Technology stack

| Layer | Technology | Purpose | Actual usage |
|---|---|---|---|
| Frontend | React 18 | UI/components and local state | Implemented. |
| Frontend build/routing | Vite 6, React Router 6 | Dev/build and SPA routes | Implemented. |
| Frontend HTTP | Axios | JSON, bearer auth, PDF blob | Implemented. |
| Backend | Python / Flask 3 | REST API and app factory | Implemented. |
| ORM/migrations | Flask-SQLAlchemy, SQLAlchemy, Flask-Migrate/Alembic | Data mapping and schema revisions | Implemented; code migration head `d870c4f29a61`. Live applied revision unverified. |
| Database | PostgreSQL (local config names database `neondb`) | Users, repositories, analysis, chunks and status | Configured; live connectivity not tested in this report. |
| Vector extension | pgvector | 1024-dimensional embeddings and cosine search | Declared in migration/query code; live extension/index not queried here. |
| Authentication | Flask-JWT-Extended, Werkzeug password hashes | API access JWT, password verification, blocklist | Implemented. |
| GitHub | OAuth 2.0 user authorization + REST API | User repository discovery and source reads | Configured; not GitHub App installation auth in inspected code. |
| Embeddings | Cloudflare Workers AI `@cf/qwen/qwen3-embedding-0.6b` | Query/document vectors, 1024 dimensions | Selected and credentials present in local config; API not called here. |
| Answer generation | Ollama `qwen3:4b` | Local answer generation via `/api/chat` | Selected in local config; runtime/model availability not checked here. |
| Optional reranker | Qwen3-Reranker adapter (TEI/Cohere-style) | Candidate reranking | Code exists; endpoint not configured locally, so RRF is used. |
| Source analysis | Python `ast`, `tree-sitter-language-pack` | Parse repository source without execution | Implemented. |
| PDF | ReportLab | Application-level PDF with tables/diagrams/page chrome | Implemented. |
| HTTP integrations | `requests` | GitHub, embeddings, reranker, Ollama calls | Implemented. |
| Secrets at rest | `cryptography` Fernet | Encrypt GitHub OAuth tokens in DB | Implemented; key values not reported. |

## 11. Architecture decisions: evidence versus interpretation

| Decision | Status | Explanation |
|---|---|---|
| Analyze snapshots rather than upload a whole repository to an LLM | **Verified behavior; rationale is interpretation** | The code imports bounded files, parses and chunks them, then retrieves a limited context. This controls request size and preserves evidence references. The source does not include a formal decision record explaining why. |
| Chunk source and functional evidence | **Verified behavior** | Chunker stores path/type/line/content hash/metadata and limits context size. Chunking makes files searchable within model input bounds. |
| Generate embeddings separately from answer text | **Verified behavior** | Cloudflare is the embedding provider; Ollama is the answer provider. The interfaces and models are configured independently. |
| PostgreSQL plus pgvector | **Verified behavior** | Relational records and vectors share repository/commit scope; GIN and HNSW index definitions support keyword and cosine search. |
| Hybrid retrieval and RRF | **Verified behavior** | Dense and keyword result lists are merged by rank, which can retain relevant candidates when either retrieval signal is weak. |
| Separate PDF rendering from frontend | **Verified behavior** | Backend service builds the PDF, route streams bytes, frontend downloads the blob. |
| BFS and DFS | **Verified code; rationale interpretation** | Traversals can bound dependency exploration in each direction. No product endpoint currently uses them. |

## 12. Security and reliability

### Implemented and verified in source

- Passwords are hashed, not stored as plaintext. User profile serializers omit password hashes (`models/user.py:12-54`).
- JWT endpoints are checked by Flask-JWT-Extended; logout blocklists the token ID; application-level handlers return safe JSON for missing/invalid/expired/revoked tokens (`app/__init__.py:74-105`, `auth_routes.py:53-101`).
- CORS is restricted to configured `FRONTEND_ORIGIN`; browser client sends bearer JWT. Default frontend API URL is local (`app/__init__.py`, `frontend/src/services/api.js`).
- Project membership gates project data; admin membership is required for project mutations and processing. Unassigned repositories are scoped to their connected user (`github_routes.py` repository access helper).
- OAuth state is random, hashed, one-use, expires after ten minutes; tokens are Fernet-encrypted before DB storage. OAuth query strings are redacted from access logs.
- GitHub requests have timeouts; repository tree/file/import limits are configurable; ingestion rejects path traversal, binary/invalid UTF-8, secrets, unsupported files and oversized content.
- Static source parsers do not import or run repository code.
- Embedding adapters validate count/dimensions/finite values; retry behavior handles rate limits and transient faults with safe log fields. API keys are not sent to the frontend.
- Processing, analysis, chunks, and search are scoped by repository and commit; many rows also carry project ID. Search readiness enforces the configured embedding model and dimension.
- Flask exceptions return generic database/unexpected errors; route logging records method/path/status and hides OAuth query strings.

### Risks and limitations found

- **OAuth mechanism mismatch:** UI wording refers to GitHub App permissions, but backend source is OAuth user-token flow. OAuth scopes/installation restrictions were not verified from runtime configuration.
- **Local background threads:** work may be lost on process termination; process-local coordination is not a multi-instance queue. A durable external worker system is needed for scale.
- **Provider availability:** local config is present but Cloudflare/Ollama availability, credentials validity, quota, and live DB schema were not tested in this report.
- **Reranker:** currently not configured; RRF output is used without learned reranking.
- **JWT refresh:** no app access-token refresh route; browser session depends on access token lifetime and re-login after expiry.
- **Database migration:** source head was read, but live applied migration state and actual HNSW/GIN indexes were not queried.
- **Static-analysis coverage:** AST/tree-sitter heuristics cannot see runtime/dynamic dependencies, generated code omitted by filters, or unsupported language constructs. Analysis output should be treated as source-backed but incomplete where parser status says so.
- **Dependency impact:** BFS/DFS are not exposed; graph construction only includes relationships that analyzers explicitly captured.
- **Conversation persistence:** no messages/conversation tables or multi-turn Q&A state are implemented.
- **Question timeout behavior:** frontend allows a long request, while Ollama generation can still time out at its configured backend limit; request duration varies by local model and context.
- **SQLite fallback:** supports tests/development but does not provide production pgvector semantics.

## 13. Architecture limitations and technical debt

### Partial or absent functionality

- **Implemented:** registration/login/logout, project/member management, GitHub OAuth repository discovery, commit-based ingestion, technical/functional analysis, Cloudflare embeddings, local Ollama answer generation, hybrid retrieval, source evidence display, PDF documentation, in-memory graph and BFS/DFS functions.
- **Partially implemented:** dependency/impact analysis (graph and traversals exist, but no user-facing endpoint or explanation workflow); reranking (adapter exists, but local endpoint is absent); repository details route (redirects); static source coverage (supported file/parser set and heuristics only).
- **Not implemented in inspected source:** application auth refresh endpoint; chat/conversation persistence; GitHub webhook synchronization; DOCX generation; impact-analysis API/UI; persistent dependency graph storage; separate project-specific functional-document generation.
- **Not verified:** production deployment topology, GitHub OAuth scopes, live database migration/index state, live Cloudflare/Ollama availability, and whether every service function is used outside the inspected route call paths.

### Performance/scalability concerns

- Background work uses one process’s threads and database polling; a task queue, shared worker leases, idempotent jobs and bounded concurrency would improve multi-instance operation.
- Keyword retrieval uses PostgreSQL full-text, while context reconstruction may query sibling chunks and module relationships. Large repositories may require query plans, partitioning, and carefully benchmarked limits.
- Cloudflare request batching is configurable; quota/rate limits can pause or fail indexing. Batch size should be tuned to observed response time and account quota.
- PDF generation loads analysis records and builds the graph in a request, so unusually large repositories may consume request time/memory.
- Technical and functional analyzers are rule/static-analysis based. Improving parsers, import resolution and evidence links will improve answers more safely than expanding unsupported model claims.

## 14. Final architecture summary

### End-to-end data flow

```mermaid
flowchart LR
  G[GitHub repository + selected branch] --> O[OAuth-authorized REST reads]
  O --> F[Filtered imported files pinned to commit]
  F --> T[Technical modules and code entities]
  T --> W[Functional features, roles, rules and workflows]
  W --> C[Hierarchical evidence chunks]
  C --> E[Cloudflare 1024d embeddings]
  E --> P[(PostgreSQL / pgvector)]
  Q[User question] --> I[Intent/query understanding]
  I --> K[PostgreSQL keyword retrieval]
  I --> V[Cloudflare query embedding + pgvector search]
  P --> K
  P --> V
  K --> R[RRF + optional reranking + context reconstruction]
  V --> R
  R --> L[Ollama qwen3:4b]
  L --> X[Per-point evidence validation + Markdown]
  X --> A[Answer + separate source evidence]
  P --> D[ReportLab project PDF]
```

### Strengths

- Explicit repository/project/user and branch/commit scope is carried through import, analysis, indexing, retrieval and documentation.
- Source evidence, file paths and line ranges are retained separately from user-facing answer prose.
- Provider integration, static analysis, retrieval, answer generation and PDF rendering have distinct service boundaries.
- Pipeline state is persisted and failures can resume from a stage; embeddings avoid regeneration where unchanged chunks are retained.
- The answer layer asks for structured output and applies an evidence-support check instead of exposing raw model output directly.

### Most important current limitations

1. Live service state (database migration/indexes, Cloudflare quota/connectivity, Ollama process/model) was not checked in this read-only source review.
2. Local processing uses Flask-process daemon threads instead of a durable distributed job queue.
3. The inspected GitHub integration is OAuth user authorization, despite UI copy that says GitHub App.
4. BFS/DFS are library-level only; no end-user impact-analysis route or UI currently invokes them.
5. Application Q&A history is not stored, and the app JWT has no refresh route.

### Directories and important files inspected

- **Frontend:** `frontend/src/main.jsx`, `App.jsx`, `context/AuthContext.jsx`, `services/api.js`, `services/authService.js`, `services/githubService.js`, `services/projectService.js`, all current pages and components including `GitHubIntegration.jsx` and `RepositoryProcessingDashboard.jsx`; `frontend/package.json`.
- **Backend app initialization/config:** `backend/run.py`, `backend/app/__init__.py`, `config.py`, `extensions.py`, `requirements.txt`.
- **API routes:** `backend/app/routes/auth_routes.py`, `project_routes.py`, `github_routes.py`, `processing_routes.py`, `functional_routes.py`, `knowledge_routes.py`, `documentation_routes.py`, `health.py`, and route blueprint composition.
- **Services:** GitHub OAuth/client, ingestion, repository/functional analysis, TypeScript and Prisma parsers, processing, chunking, embedding, knowledge build, query understanding, keyword/vector/hybrid retrieval, reranking, context reconstruction, answer generation, dependency graph, and PDF documentation.
- **Models/migrations:** `backend/app/models/*.py`, `backend/migrations/env.py`, `backend/migrations/alembic.ini`, and `backend/migrations/versions/*.py`.
- **Configuration:** inspected only non-secret keys/status from `backend/.env`; no credential values were printed or included.

### Not verified in this investigation

- The actual applied Alembic revision and deployed PostgreSQL column/index definitions.
- Live reachability/quota of Cloudflare Workers AI and whether the Cloudflare model request succeeds now.
- Live Ollama availability/model residency and actual answer latency.
- GitHub OAuth granted scopes, any GitHub organization policy, and webhook configuration outside this source tree.
- External production hosting, reverse-proxy/TLS settings, worker topology, backups, monitoring, or disaster recovery.
