# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

LAMB (Learning Assistants Manager and Builder) is an open-source platform for educators to create AI-based learning assistants integrated with LMS (Moodle) via LTI. It features a no-code assistant builder, multi-model LLM support, RAG knowledge bases, multi-tenant organizations, and privacy-first design.

## Development Commands

### Starting the native stack

For a new local installation follow the [native installation guide](Documentation/installation/native-09.md). The setup script creates a root `.env` and leaves an existing file alone.

```bash
bash scripts/setup.sh
bash scripts/deploy-native.sh --expected-revision "$(git rev-parse HEAD)"
```

For an existing school, review the [upgrade instructions](Documentation/native-student-chat-upgrade.md) and confirm a recoverable backup before starting. The deployment script uses `docker-compose.next.yaml`. See the installation guide for production, optional services and GPU support.

### Running services individually (without Docker)
```bash
# Backend (FastAPI on port 9099)
cd backend && PORT=9099 uvicorn main:app --port 9099 --host 0.0.0.0 --forwarded-allow-ips '*' --reload

# Frontend dev server (Svelte on port 5173)
cd frontend/svelte-app && npm run dev -- --host 0.0.0.0

# KB Server (port 9090)
cd lamb-kb-server-stable/backend && uvicorn main:app --host 0.0.0.0 --port 9090 --reload

# Library Manager (port 9091)
cd library-manager && source .venv/bin/activate
cd backend && LAMB_API_TOKEN=your-token uvicorn main:app --host 0.0.0.0 --port 9091 --reload
```

### Frontend (from `frontend/svelte-app/`)
```bash
npm run build        # production build
npm run check        # svelte-kit sync + svelte-check (type checking)
npm run lint         # prettier --check + eslint
npm run format       # prettier --write
npm run test:unit    # vitest
```

### Playwright E2E tests (from `testing/playwright/`)
```bash
# Copy .env.sample to .env and configure first
npm test                                            # all tests
npx playwright test tests/some_test.spec.js         # single test file
npx playwright test -g "test name"                  # single test by name
npm run test:headed                                 # visible browser
npm run test:ui                                     # interactive UI mode
npm run report                                      # view HTML report
```
Playwright config: 90s timeout per test, 10s assertion timeout, parallel disabled, global-setup handles auth via `.auth/state.json`.

### KB Server tests (from `lamb-kb-server-stable/backend/tests/`)
```bash
pytest test_*.py               # isolated service tests
pytest -m "not slow"           # skip slow tests
```

### Library Manager tests (from `library-manager/`)
```bash
# Setup (first time only)
python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[all,dev]"

# Run tests
pytest tests/ -v --deselect=tests/test_import_plugins.py::test_youtube_import
pytest tests/ --cov=backend    # with coverage report
ruff check backend/ tests/ --select E,F,W,I,UP,SIM --target-version py311  # lint
```
The YouTube transcript test may contact an external service. The offline command skips it.

### Applying backend env changes in Docker

Keep the same environment file, project name and overlays when running the deploy script again. Recreate containers to apply configuration changes. Restarting a container preserves its earlier environment.

## API Reference

The backend (FastAPI) auto-generates an OpenAPI spec at `http://localhost:9099/openapi.json`. When the server is running, this is the definitive source for all available endpoints, request/response schemas, and auth requirements.

## Architecture

### Application entry points

`backend/main.py` mounts LAMB under `/lamb` and the Creator routes under `/creator`. It also serves the public `/v1` endpoints. Creator handles sign-in and file uploads. LTI launches enter the relevant activity. See `backend/lamb/modules/chat/` for student chat and `backend/lamb/modules/file_evaluation/` for supervised assessment.

### Services (ports)
| Service | Port | Purpose |
|---------|------|---------|
| Frontend (Svelte dev) | 5173 | SvelteKit dev server, proxies `/creator` and `/lamb` to backend |
| Backend (FastAPI) | 9099 | Main API server, also serves built frontend SPA in production |
| Native chat and assessment | 9099 | Browser applications served by LAMB at `/m/chat` and `/m/file-eval` |
| KB Server | 9090 | Knowledge base document ingestion, embedding, vector search |
| Library Manager | 9091 | Document repository — imports files into structured markdown with permalinks |

### Completion Pipeline (plugin system)
Completions flow through a plugin pipeline in `backend/lamb/completions/`:
- **Connectors** (`connectors/`) — LLM providers: `openai.py`, `ollama.py`, `bypass.py`
- **RAG processors** (`rag/`) — `simple_rag.py`, `context_aware_rag.py`, `rubric_rag.py`, `single_file_rag.py`, `no_rag.py`
- **Prompt processors** (`pps/`) — message augmentation before LLM call

Plugin hooks: `before_completion` → `run_completion` → `after_completion`

### Multi-Tenancy
Organizations are the tenant boundary. Each org isolates users, assistants, KBs, and config. Roles: `owner`, `admin`, `member`. User types: `creator` (builds assistants) vs `end_user` (native chat only, with password sign-in controlled by `LAMB_ALLOW_END_USER_PASSWORD_SIGNIN`).

### Library Manager (`library-manager/`)

A separate microservice (FastAPI, port 9091) that serves as a **document repository**. It imports documents into a structured, permalinkable markdown format. It does NOT chunk, embed, or interact with vector databases — that is the KB Server's responsibility.

**Terminology:** Libraries **IMPORT** content (document repository). Knowledge Bases **INGEST** content (chunking + embedding). These terms are used consistently throughout the codebase and must not be confused.

**Key decisions:**
- LAMB is the only caller. Single bearer token auth, no user-level ACL (LAMB handles that).
- Imports are processed asynchronously via a persistent SQLite-backed job queue with semaphore-controlled concurrency.
- API keys are sent per-request and held in memory only — never persisted to disk.
- Every imported document is stored in a common structured format: `metadata.json` + `source_ref.json` + `original/` + `content/full.md` + `content/pages/` + `content/images/`.
- Five import plugins (simple, markitdown, markitdown_plus, url, youtube), each governed by a tri-state env var (`DISABLE|SIMPLIFIED|ADVANCED`).
- Internal service: no CORS, no published ports, non-root Docker container, single-instance file lock.
- 52 tests, 80% coverage. Full README at `library-manager/README.md`.

**LAMB integration:** Creator Interface endpoints (`/creator/libraries/...`) validate ACL and proxy to the Library Manager. The `lamb-cli` commands (`lamb library ...`) are in `lamb-cli/src/lamb_cli/commands/library.py`. Svelte frontend at `/libraries` route with components in `frontend/svelte-app/src/lib/components/libraries/`.

### Database
- **LAMB DB** stores accounts and conversations in `lamb_v4.db` under `LAMB_DB_PATH`. See `backend/lamb/database_manager.py`, `backend/lamb/migrations.py` and `backend/lamb/conversations.py`. LAMB handles authentication and sessions. Older installations can import historical Open WebUI data offline.
- **Migration compatibility.** The first docstring line of each numbered migration supplies its stored name. Preserve that line. To clarify a shipped migration, edit the following lines or use a comment. Add each new identity to `backend/tests/fixtures/schema_version_names.json` and run `tests/test_migration_runner.py` from `backend/`. Keep the old names so the test represents existing schools.
- **ChromaDB** — vector store for KB embeddings, collections scoped per org+user.
- **Library Manager DB** — SQLite with WAL mode (`library-manager/data/library-manager.db`). Schema in `library-manager/backend/database/models.py`. Managed by SQLAlchemy `create_all` (no Alembic migrations yet).

### Frontend
Svelte 5 + SvelteKit + Vite + TailwindCSS 4. The frontend contains JavaScript with JSDoc and TypeScript. I18n via `svelte-i18n` with locales in `frontend/svelte-app/src/lib/locales/` (en, es, ca, eu). API services in `frontend/svelte-app/src/lib/services/`. Reactive state in `frontend/svelte-app/src/lib/stores/`.

## Code Style

- **Python**: PEP 8. FastAPI with async/await.
- **Frontend**: Follow the existing JavaScript or TypeScript conventions of the module. Prettier + ESLint + Svelte plugin. TailwindCSS for styling.

## Key Configuration

- HTML response policy defaults to `LAMB_CSP_MODE=report-only`. Set `LAMB_CSP_FRAME_ANCESTORS` for every LMS frame and `LAMB_CSP_CONNECT_ORIGINS` for split APIs before enforcing. See [browser policy and rollout](backend/README.md).

- Docker Compose uses the root `.env`. The following paths apply to individual development servers.
- Backend env: `backend/.env` (copy from `backend/.env.example`)
- KB Server env: `lamb-kb-server-stable/backend/.env` (copy from `.env.example`)
- Library Manager env: `library-manager/backend/.env` (copy from `.env.example`) — requires `LAMB_API_TOKEN`
- Playwright env: `testing/playwright/.env` (copy from `.env.sample`)
- Frontend runtime config: `frontend/svelte-app/static/config.js` (copy from `config.js.sample`)
- Docker orchestration: `docker-compose.next.yaml` (+ `.gpu` / `.prod` overrides). See the [native installation guide](Documentation/installation/native-09.md#development) for the root `.env` and hot reload.
- Reverse proxy: `Caddyfile.next` (used by `docker-compose.next.prod.yaml`)

## Vendored Dependencies — Do Not Modify

Keep changes to the `lamb-kb-server-stable/` snapshot in its upstream repository. The native stack runs without an Open WebUI service. Treat `frontend/build/` as generated output.

Note: `library-manager/` is NOT vendored — it is developed in-tree as part of this repository. Edit freely.

## Version Bumping

Dev version lives in `frontend/svelte-app/scripts/generate-version.js`. Run `node frontend/svelte-app/scripts/generate-version.js` to regenerate `src/lib/version.js`. Only commit the generator script change, not the generated file.

## Git commits 

* DO NOT include authoriship information in commits (No Co-authored-By, signed-off-by , or similar)
* Commit messages should be concise and descriptive without aditional metadata.
* Include the Issue ID in commit messages like #{issue number} 
 