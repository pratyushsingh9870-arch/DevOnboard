# DevOnboard

**Turn public GitHub repositories into onboarding documentation, architecture guides, and cross-platform setup scripts.**

DevOnboard inspects a public GitHub repository's file tree, languages, and dependency manifests in one consolidated pass, synthesizes `README.md`, `SETUP.md`, and `ARCHITECTURE.md` via OpenRouter (`openrouter/free`), and deterministically generates `setup.sh`, `setup.ps1`, and conditional `docker-compose.yml` artifacts—packaged in a React + FastAPI application deployed on Vercel.

**Live Demo:** [https://devonboard-eta.vercel.app](https://devonboard-eta.vercel.app) · **API Docs:** [https://devonboard-eta.vercel.app/docs](https://devonboard-eta.vercel.app/docs) · **Video Walkthrough:** [DEMO.md](DEMO.md)

### Why This Project Exists & Key Engineering Highlights
- **Consolidated, Concurrent GitHub Inspection:** Parallelizes metadata, commit SHA, recursive Git tree, and primary manifest reads (`ThreadPoolExecutor`), skipping secondary `examples/`/`tests/`/`docs/` manifests when primary app manifests exist.
- **Commit-SHA Caching with Session Isolation:** Caches public repository documentation in PostgreSQL keyed by `{owner/repo}@{commit_sha}@{generation_version}` while isolating user history via HMAC-signed `HttpOnly` session cookies.
- **Defensive Integration & Badge Sanitization:** Rejects private repositories, strips unverified AI/external badge URLs, encodes shields.io static badges safely (`-` → `--`), and enforces persistent PostgreSQL fixed-window rate limits.
- **Single-Click Package Export:** Bundles all generated Markdown and setup script files client-side into a downloadable `.zip` archive.

![DevOnboard Home Page](screenshots/home.png)

---

## Application Previews

| Generated README & Verified Badges | Architecture View |
|---|---|
| ![Generated README](screenshots/readme-output.png) | ![Architecture View](screenshots/architecture.png) |

| Setup Guide | Session-Scoped Dashboard |
|---|---|
| ![Setup Guide](screenshots/setup-guide.png) | ![Repository Dashboard](screenshots/dashboard.png) |

---

## Architecture

DevOnboard runs as a single Vercel project using [Vercel Services](vercel.json). Vercel routes `/api/*`, `/health`, `/docs`, `/redoc`, and `/openapi.json` to the FastAPI backend function and serves the React/Vite SPA for all remaining routes.

```mermaid
flowchart LR
    U["Browser (React + Vite SPA)"]
    V["Vercel Services Router"]
    FE["Frontend Service (frontend/dist)"]
    BE["Backend Service (FastAPI / app.main:app)"]
    DB[("Neon PostgreSQL")]
    GH["GitHub REST API (PyGithub)"]
    AI["OpenRouter API (openrouter/free)"]

    U -->|"Same-origin /api/*, /docs, /health"| V
    U <-->|"Signed HttpOnly cookie (devonboard_session)"| BE
    V -->|"Static assets & SPA fallback"| FE
    V -->|"ASGI requests"| BE

    BE <-->|"Repositories, docs, doc_cache & rate_limits"| DB
    BE -->|"Concurrent tree, commit SHA & manifest reads"| GH
    BE -->|"Cache miss only"| AI
```

---

## Engineering Decisions

### 1. Documentation Generation & Safety Pipeline
1. **URL & Public-Only Enforcement:** `GitHubService` validates `https://github.com/owner/repo` or `owner/repo` inputs and checks `repo.private` / `repo.visibility` immediately so private repositories accessible to a host `GITHUB_TOKEN` are never read or exposed.
2. **Sensitive File Filtering:** Paths matching `.env`, `.env.*` (except `.env.example`), `.pem`, `.key`, and credential files are excluded from inspection, and token-like patterns are redacted before any context reaches OpenRouter.
3. **Structured AI Validation:** `AIService` calls `openrouter/free` with a 90-second timeout and one bounded retry for transient failures, parses `===README===`, `===SETUP===`, and `===ARCHITECTURE===` markers, and raises typed HTTP errors (`429`, `502`, `503`, `504`) instead of saving empty or `null` results.
4. **Badge Sanitization:** `inject_repo_stats` strips unverified external/AI badge URLs, prefers `license_spdx` (such as `BSD-3-Clause`), encodes shields.io segments (`-` → `--`, `_` → `__`, URL-encoding), and omits language or license badges when metadata is unavailable.
5. **Template-Based Script Generation:** `ScriptGenerator` creates `setup.sh`, `setup.ps1`, and conditional `docker-compose.yml` (only when a `Dockerfile` or Compose file exists in the repository).

> **Warning:** Generated scripts (`setup.sh`, `setup.ps1`, and `docker-compose.yml`) are untrusted template-derived outputs and are never executed by DevOnboard. Always review generated scripts and configuration files before running them locally.

### 2. Commit-SHA Caching & Session Isolation
- **Cache Key:** Public repository documentation is stored in `doc_cache` under `{owner/repo}@{commit_sha}@{generation_version}` (using `repo.get_branch(default_branch).commit.sha`, with fallback to the Git tree SHA if branch lookup fails).
- **Invalidation:** New commits on the default branch change `commit_sha`, and incrementing `GENERATION_VERSION` in [docs.py](backend/app/api/docs.py) invalidates older prompt/format outputs across all repositories.
- **Session Isolation:** Each caller receives an HMAC-signed `HttpOnly` cookie (`devonboard_session`) from the FastAPI backend. `GET /api/repos/list` and `GET /api/docs/repo/{owner}/{repo}` return only `repositories` and `documentation` rows belonging to that caller's verified session, so repeat runs reuse cached generation safely without exposing other visitors' history.
- **Persistent Rate Limiting:** `rate_limits` stores fixed-window request counters keyed by HMAC-hashed client IP + time window in PostgreSQL (with an in-memory fallback if the database is unreachable), returning `429 Too Many Requests` with `Retry-After`.

---

## Tech Stack

| Layer | Technologies |
|---|---|
| Frontend | React 19, Vite 8, Tailwind CSS 3, React Router DOM 7, Axios, `react-markdown`, `remark-gfm`, `lucide-react` |
| Backend | Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2.x, Pydantic Settings, PyGithub, OpenAI Python SDK |
| Database | Neon PostgreSQL (`psycopg[binary]` v3 in production), SQLite (local fallback) |
| AI Provider | OpenRouter (`openrouter/free`) |
| Hosting | Vercel (single-project Vercel Services with Fluid Compute) |

---

## Local Setup (From a Clean Clone)

### Prerequisites
- Python `3.12+` (also verified locally on Python `3.13`)
- Node.js `18+` and `npm`
- A GitHub Personal Access Token (public repo read access)
- An OpenRouter API key

### 1. Backend

```bash
git clone https://github.com/pratyushsingh9870-arch/DevOnboard.git
cd DevOnboard/backend

python3 -m venv venv
source venv/bin/activate             # Windows: venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-dev.txt  # Optional: installs pytest for local tests

cp .env.example .env
# Add your GITHUB_TOKEN and OPENROUTER_API_KEY in backend/.env (never commit .env)

python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 2. Frontend

In a second terminal:

```bash
cd DevOnboard/frontend
npm install
npm run dev
```

Open `http://localhost:5173`. [vite.config.js](frontend/vite.config.js) proxies `/api`, `/health`, `/docs`, `/redoc`, and `/openapi.json` to `http://127.0.0.1:8000` to mirror production same-origin routing.

---

## Technical Reference (API, Environment & Project Structure)

<details>
<summary>API Endpoints (7 active routes, plus debug-only health checks)</summary>

| Method | Endpoint | Rate Limit | Description |
|---|---|---|---|
| `POST` | `/api/docs/generate-complete` | `5` / hour / IP | Analyze public repo, generate docs (or reuse commit cache) & scripts, save to session |
| `POST` | `/api/docs/generate-scripts` | `15` / hour / IP | Generate Bash, PowerShell, and conditional Docker Compose scripts only |
| `POST` | `/api/repos/analyze` | `15` / hour / IP | Analyze public repo metadata, file count, and tech stack; save to session |
| `GET` | `/api/repos/list` | — | List repositories analyzed in the caller's current session |
| `GET` | `/api/docs/repo/{owner}/{repo}` | — | Retrieve saved documentation and regenerated scripts for the caller's session |
| `GET` | `/health` | — | Health check (`{"status": "healthy"}`) |
| `GET` | `/docs` | — | Interactive OpenAPI / Swagger UI |

`/api/docs/test` and `/api/repos/test` are debug-only endpoints and return `404` when `DEBUG=False`.

</details>

<details>
<summary>Environment Variables (placeholders only)</summary>

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Production | `sqlite:///./devonboard.db` | PostgreSQL connection string (`POSTGRES_URL` also accepted; `postgres://` normalized) |
| `SECRET_KEY` | Production | `dev-secret-key-change-in-production` | Secret key for HMAC session cookie signing and rate-limit IP hashing |
| `GITHUB_TOKEN` | Recommended | `""` | GitHub PAT (5,000 req/hr authenticated vs. 60 req/hr unauthenticated) |
| `OPENROUTER_API_KEY` | Yes | `""` | OpenRouter API key for documentation generation |
| `OPENROUTER_MODEL` | No | `openrouter/free` | OpenRouter model identifier |
| `DEBUG` | No | `False` | Enables debug-only `/test` routes and local CORS origins when `True` |
| `CORS_ORIGINS` | No | `""` | Comma-separated allowed origins if frontend and backend are hosted separately |
| `RATE_LIMIT_GENERATE_MAX` | No | `5` | Max `/generate-complete` requests per IP per window |
| `RATE_LIMIT_ANALYZE_MAX` | No | `15` | Max `/analyze` and `/generate-scripts` requests per IP per window |
| `RATE_LIMIT_WINDOW_SECONDS` | No | `3600` | Fixed rate-limit window duration in seconds |
| `VITE_API_URL` | No | `""` | Optional frontend API base URL override (leave unset for same-origin `/api`) |

</details>

<details>
<summary>Project Structure</summary>

```text
devonboard/
├── vercel.json                      # Vercel Services routing & FastAPI maxDuration
├── .vercelignore
├── DEMO.md
├── screenshots/
├── backend/
│   ├── .python-version              # Python 3.12 runtime for Vercel
│   ├── .env.example
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── tests/
│   │   └── test_regression.py       # Regression test suite
│   └── app/
│       ├── main.py                  # FastAPI entrypoint & lifespan DB init
│       ├── config.py                # Pydantic settings & DB URL normalization
│       ├── database.py              # SQLAlchemy engine & session management
│       ├── security.py              # Signed session cookies & DB rate limiting
│       ├── api/
│       │   ├── docs.py              # Doc generation, cache & badge injection
│       │   └── repos.py             # Repo analysis & session repo history
│       ├── models/
│       │   ├── repository.py
│       │   ├── documentation.py
│       │   ├── doc_cache.py
│       │   ├── rate_limit.py
│       │   └── user.py
│       └── services/
│           ├── github_service.py    # Parallelized GitHub API & secret filtering
│           ├── ai_service.py        # OpenRouter client, prompts & validation
│           └── script_generator.py  # Bash, PowerShell & Docker Compose templates
└── frontend/
    ├── index.html
    ├── package.json
    ├── vite.config.js               # Local /api dev proxy
    └── src/
        ├── App.jsx
        ├── index.css                # Tailwind & Markdown readability styles
        ├── components/Navbar.jsx
        ├── pages/
        │   ├── Home.jsx
        │   ├── Results.jsx
        │   └── Dashboard.jsx
        ├── services/api.js
        └── utils/zip.js             # Client-side ZIP archive builder
```

</details>

---

## Testing & Deployment

```bash
# Backend regression suite (uses SQLite + mocked GitHub/OpenRouter clients)
cd backend
./venv/bin/python -m pytest tests/test_regression.py -v

# Frontend lint & production bundle
cd ../frontend
npm run lint
npm run build
```

- **Vercel Services ([vercel.json](vercel.json)):** Configures `frontend` (`framework: "vite"`, `outputDirectory: "dist"`) and `backend` (`framework: "fastapi"`, `entrypoint: "app.main:app"`, `maxDuration: 300` under Fluid Compute) with [backend/.python-version](backend/.python-version) set to `3.12`.
- **Neon PostgreSQL:** The production Neon database is connected manually by setting `DATABASE_URL` in the Vercel project's Environment Variables alongside `SECRET_KEY`, `GITHUB_TOKEN`, `OPENROUTER_API_KEY`, and `DEBUG=False`. SQLAlchemy creates tables automatically on startup via FastAPI's `lifespan` hook.

---

## Benchmark Observations (`pallets/flask`)

The timings below are **individual local benchmark observations** recorded against `https://github.com/pallets/flask` from a local workstation connected to Neon PostgreSQL, GitHub API, and OpenRouter (`openrouter/free`). They are single-run observations rather than universal averages or latency guarantees (upstream `openrouter/free` response times vary with model routing and queue load):

| Metric | Observed Measurement | Context |
|---|---:|---|
| GitHub analysis (before optimization) | `6.63s` | Sequential REST calls including secondary example manifests |
| GitHub analysis (after optimization) | `2.97s` | Concurrent metadata + manifest reads via `ThreadPoolExecutor` |
| Cold generation (cache miss) | `16.59s` | Full pass (`github_ms: 2971.2`, `ai_ms: 11616.5`, `db_ms: 1386.8`) |
| Cached retrieval (cache hit) | `3.56s–4.27s` | Reuses `doc_cache` (`ai_ms: 0.0`) after GitHub validation & DB session write |
| Backend regression suite | `12 passed` | `pytest tests/test_regression.py` (SQLite + mocked external APIs) |

---

## Limitations & Future Improvements

- **Free-Tier AI Variance:** `openrouter/free` dynamically routes across free community models, so cold generation time (~15–60s) and occasional rate limits depend on upstream availability.
- **Public Repositories Only:** Private repositories are blocked intentionally so the public demo cannot expose private code via the host token.
- **Manifest-Level Context:** Analysis inspects repository structure, README, and primary dependency manifests rather than full-repository AST indexing or RAG-based Q&A.
- **Session-Scoped History:** History uses a 30-day signed `HttpOnly` cookie rather than user accounts (`backend/app/api/auth.py` is currently an empty placeholder).
- **Future Work:** Streaming generation progress over SSE, broader multi-language manifest support, optional user accounts, and Alembic migrations.
