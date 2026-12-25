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

# Old KB Server (port 9090), only for assistants made before 1.0
cd lamb-kb-server-stable/backend && uvicorn main:app --host 0.0.0.0 --port 9090 --reload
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

### Library tests (from `backend/`)
```bash
pytest tests/library                    # imports, timeouts, recovery, cleanup
LAMB_LIVE_TESTS=1 pytest tests/library  # also downloads a real YouTube transcript
```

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
| Old KB Server | 9090 | Only where assistants made before 1.0 still use it |

### Completion Pipeline (plugin system)
Completions flow through a plugin pipeline in `backend/lamb/completions/`:
- **Connectors** (`connectors/`) — LLM providers: `openai.py`, `ollama.py`, `bypass.py`
- **RAG processors** (`rag/`) — `context_aware_rag.py`, `rubric_rag.py`, `no_rag.py`. The others answer only for assistants made before 1.0
- **Prompt processors** (`pps/`) — message augmentation before LLM call

Plugin hooks: `before_completion` → `run_completion` → `after_completion`

### Multi-Tenancy
Organizations are the tenant boundary. Each org isolates users, assistants, KBs, and config. Roles: `owner`, `admin`, `member`. Creators sign in to LAMB. Learners enter through their LTI activity.

### Library (`backend/lamb/library/`)

The document repository. It imports documents into a structured markdown format with permalinks. It does not chunk or embed. That belongs to the Knowledge Bases. See its [developer guide](backend/lamb/library/README.md).

**Terminology:** Libraries **IMPORT** content (document repository). Knowledge Bases **INGEST** content (chunking + embedding). Keep the two words apart.

- It runs inside LAMB, with its own SQLite file and folder under `LAMB_LIBRARY_PATH`. It is always on.
- `backend/creator_interface/library_router.py` checks access. `operations.py` trusts its caller.
- One LAMB worker owns the persistent import queue. Each conversion runs in a short-lived process under an unprivileged user with a time limit.
- Provider keys are read from the organization when a job starts. Only keys declared by the plugin reach the converter. They are never stored with the job.
- Every document is stored as `metadata.json` + `source_ref.json` + `original/` + `content/full.md` + `content/pages/` + `content/images/`.
- Five import plugins (simple, markitdown, markitdown_plus, url, youtube), each governed by `PLUGIN_<NAME>=DISABLE|SIMPLIFIED|ADVANCED`.
- Commands are in `lamb-cli/src/lamb_cli/commands/library.py`. The Creator pages are in `frontend/svelte-app/src/lib/components/libraries/`.

### Knowledge Bases (`backend/lamb/knowledge/`)

They are built from Library documents and live in the Library's SQLite file. Search is exact and needs no vector server. `backend/creator_interface/knowledge_router.py` checks access. In `kb_registry`, `engine` is `lamb` for these and `kb_server` for the ones on the old KB Server.

The old KB Server answers only for assistants made before 1.0. LAMB 1.2 removes it. Nothing new can be created or ingested there (`legacy_knowledge.py`). `backend/lamb/legacy_moves.py` copies its material and moves one assistant at a time. Compose starts it with `--profile old-kb`, which `deploy-native.sh` adds when its volumes exist.

### Database
- **LAMB DB** stores accounts and conversations in `lamb_v4.db` under `LAMB_DB_PATH`. See `backend/lamb/database_manager.py`, `backend/lamb/migrations.py` and `backend/lamb/conversations.py`. LAMB handles authentication and sessions. Older installations can import historical Open WebUI data offline.
- **Migration compatibility.** The first docstring line of each numbered migration supplies its stored name. Preserve that line. To clarify a shipped migration, edit the following lines or use a comment. Add each new identity to `backend/tests/fixtures/schema_version_names.json` and run `tests/test_migration_runner.py` from `backend/`. Keep the old names so the test represents existing schools.
- **ChromaDB** belongs to the old KB Server.
- **Library DB** is SQLite in WAL mode (`library-manager.db` under `LAMB_LIBRARY_PATH`). Models are in `backend/lamb/library/database/models.py`. Alembic upgrades it at startup.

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
- Playwright env: `testing/playwright/.env` (copy from `.env.sample`)
- Frontend runtime config: `frontend/svelte-app/static/config.js` (copy from `config.js.sample`)
- Docker orchestration: `docker-compose.next.yaml` (+ `.gpu` / `.prod` overrides). See the [native installation guide](Documentation/installation/native-09.md#development) for the root `.env` and hot reload.
- Reverse proxy: `Caddyfile.next` (used by `docker-compose.next.prod.yaml`)

## Vendored Dependencies — Do Not Modify

Keep changes to the `lamb-kb-server-stable/` snapshot in its upstream repository. The native stack runs without an Open WebUI service. Treat `frontend/build/` as generated output.

## Version Bumping

Dev version lives in `frontend/svelte-app/scripts/generate-version.js`. Run `node frontend/svelte-app/scripts/generate-version.js` to regenerate `src/lib/version.js`. Only commit the generator script change, not the generated file.

## Git commits 

* DO NOT include authoriship information in commits (No Co-authored-By, signed-off-by , or similar)
* Commit messages should be concise and descriptive without aditional metadata.
* Include the Issue ID in commit messages like #{issue number} 
 