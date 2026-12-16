# LAMB Library Manager

Document repository microservice for the [LAMB](https://github.com/Lamb-Project) platform. Imports documents into a structured, permalinkable markdown format that can later be consumed by the KB Server for chunking and embedding.

**Terminology:** The Library Manager **imports** content (converts documents into a structured repository). The KB Server **ingests** content (chunks, embeds, and stores vectors). These are distinct operations — this service only handles the first.

## What it does

- **Imports documents** from files (PDF, DOCX, PPTX, XLSX, HTML, TXT, MD, etc.), URLs (via Firecrawl), and YouTube videos (via yt-dlp)
- **Converts to a common format:** every imported document produces `metadata.json` + `source_ref.json` + original file + extracted markdown (`full.md`) + per-page breakdown + extracted images
- **Serves content** via API — full markdown, individual pages, images, original files, metadata
- **Generates stable permalinks** for every piece, used for citation in RAG results
- **Manages libraries** — multiple named libraries per organization, each containing imported items
- **Exports/imports** libraries as ZIP files for portability

## What it does NOT do

- Chunk, embed, or store vectors (KB Server's responsibility)
- Enforce user-level access control (LAMB handles ACL and sends pre-authorized requests)
- Manage organizations, users, or assistants (LAMB's responsibility)

## Architecture

The Library Manager is one of three services in the LAMB platform:

```
LAMB Backend (orchestrator, ACL, RAG) ──► Library Manager (this service)
                                      ──► KB Server (chunking, embedding, vector search)
```

LAMB initiates all requests. The Library Manager trusts requests authenticated with the service bearer token (`LAMB_API_TOKEN`). It runs on an isolated Docker network with no published ports.

### Async processing

File imports are processed asynchronously:

1. The API accepts an upload and returns immediately with `{ item_id, job_id, status: "processing" }`.
2. Jobs are persisted to SQLite (`import_jobs` table) so they survive service restarts.
3. Each active plugin gets a fresh Python process and a private staging directory.
4. A semaphore caps concurrency at `MAX_CONCURRENT_IMPORTS` (default 3).
5. The manager sends the selected job and its API keys through standard input.
   The worker publishes the staged files only after successful exit and a check
   that the item still exists. Keys stay out of job records and command lines.

#### Plugin deadline

A timed-out thread could keep the slot busy and overwrite a recorded failure.
A subprocess costs one interpreter startup and more memory per slot, and lets
the manager stop the plugin and its converter processes together. Files stay
on the same filesystem under `DATA_DIR`. The conversion, copying and document
writes run in the subprocess. Publication and the final transaction run in
the parent. Process isolation controls the lifetime of trusted plugin code.
It provides no security sandbox.

The existing `IMPORT_TASK_TIMEOUT_SECONDS` is a hard deadline. It defaults to
600 seconds, set with `LIBRARY_MANAGER_IMPORT_TIMEOUT` in Compose. A timeout
stops the private process group and marks both job and item failed. Inspect
`processing_stats.timed_out` and `processing_stats.timeout_seconds` on the item
status endpoint. The worker waits for the child to exit before releasing the
slot. Run the container with an init process to reap orphaned helpers.
Restart clears abandoned staging directories and recovers interrupted jobs.
A restart discards in-memory credentials. Jobs needing a key may need resubmission.

Plugin authors should register an importable class at module scope. Keep
discovery and constructors cheap. A fresh interpreter loads the plugin for
each job. Return JSON-compatible metadata and source references. Keep secrets
out of results and files. Write scratch files in the supplied temporary
directory, leave subprocesses in the same process group, and wait for them
before returning. Set short network timeouts. Avoid irreversible side effects.
A hard stop can interrupt the plugin before any cleanup code runs.

### Plugin system

Each source type (file, URL, YouTube) is handled by a pluggable import plugin. Plugins receive a source and produce an `ImportResult` containing full markdown text, optional per-page breakdown, optional extracted images, and metadata. All plugins converge to the same structured disk format regardless of source type.

| Plugin | Sources | Notes |
|--------|---------|-------|
| `simple_import` | .txt, .md, .html | Direct text read, no conversion |
| `markitdown_import` | .pdf, .docx, .pptx, .xlsx, + more | MarkItDown conversion to markdown |
| `markitdown_plus_import` | Same as above | Enhanced: image extraction + optional LLM descriptions via OpenAI Vision |
| `url_import` | URLs | Web crawling via Firecrawl |
| `youtube_transcript_import` | YouTube URLs | Transcript download via yt-dlp |

Plugins can be disabled or put in simplified mode via environment variables: `PLUGIN_<NAME>=DISABLE|SIMPLIFIED|ADVANCED`.

### Structured content format

Every imported document is stored on disk as:

```
data/content/{org_id}/{library_id}/{item_id}/
├── metadata.json           # Title, source, permalinks, import plugin, etc.
├── source_ref.json         # Original source reference (file/url/youtube)
├── original/               # Original document (hosted copy)
│   └── document.pdf
└── content/
    ├── full.md             # Full extracted markdown
    ├── pages/              # Per-page breakdown (if applicable)
    │   ├── page_001.md
    │   └── page_002.md
    └── images/             # Extracted images
        └── img_001.png
```

Permalink URLs follow the pattern `/docs/{org}/{lib}/{item}/content/full.md` and are served through LAMB's reverse proxy with ACL enforcement.

## Development

### Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[all,dev]"
```

### Running locally

```bash
cp backend/.env.example backend/.env
# Edit backend/.env — set LAMB_API_TOKEN at minimum

cd backend
LAMB_API_TOKEN=your-token uvicorn main:app --host 0.0.0.0 --port 9091 --reload
```

### Running tests

```bash
pytest tests/ -v
```

Tests use an in-process ASGI client (httpx + FastAPI) with a temporary SQLite database. No external services are required — the YouTube test uses a live video with reliable subtitles, and the URL import test verifies the error path since Firecrawl is not available in the test environment.

### Docker

```bash
docker build -t lamb-library-manager .
docker run --init -p 127.0.0.1:9091:9091 -e LAMB_API_TOKEN=your-token lamb-library-manager
```

## API overview

All endpoints except `/health` require `Authorization: Bearer {LAMB_API_TOKEN}`.

| Group | Endpoints |
|-------|-----------|
| System | `GET /health`, `GET /plugins` |
| Libraries | `POST /libraries`, `GET /libraries/{id}`, `DELETE /libraries/{id}`, `GET /libraries?organization_id=`, `GET/PUT /libraries/{id}/import-config` |
| Importing | `POST /libraries/{id}/import/file`, `POST /libraries/{id}/import/url`, `POST /libraries/{id}/import/youtube` |
| Content | `GET /libraries/{id}/items`, `GET /libraries/{id}/items/{item_id}`, `GET .../content`, `GET .../content/pages/{page}`, `GET .../content/images/{img}`, `GET .../original/{filename}`, `GET .../metadata`, `GET .../source_ref`, `GET .../status`, `DELETE .../items/{item_id}` |
| Export/Import | `GET /libraries/{id}/export`, `POST /libraries/import?organization_id=` |

Full OpenAPI spec available at `http://localhost:9091/docs` when the service is running.

## Configuration

All configuration is via environment variables (see `backend/.env.example`):

| Variable | Default | Description |
|----------|---------|-------------|
| `LAMB_API_TOKEN` | *(required)* | Bearer token for authenticating requests from LAMB |
| `PORT` | `9091` | Server port |
| `DATA_DIR` | `data` | Base directory for SQLite DB and content files |
| `MAX_CONCURRENT_IMPORTS` | `3` | Max parallel import jobs |
| `IMPORT_TASK_TIMEOUT_SECONDS` | `600` | Hard plugin timeout in seconds |
| `LOG_LEVEL` | `INFO` | Logging level |
| `PERMALINK_PREFIX` | `/docs` | URL prefix for permalinks in metadata.json |
| `PLUGIN_<NAME>` | `ADVANCED` | Per-plugin governance: `DISABLE`, `SIMPLIFIED`, or `ADVANCED` |

### Creator import limits

The LAMB backend admits at most 10 requests per Creator in a rolling minute and
100 per organization in a rolling hour. Set `LAMB_LIBRARY_IMPORTS_PER_USER_MINUTE`
and `LAMB_LIBRARY_IMPORTS_PER_ORG_HOUR` on LAMB to change these thresholds. Use
positive integers. Missing or invalid values use the defaults.

File, URL, YouTube and ZIP imports share both limits. LAMB checks access to the
destination library before spending a slot. Every admitted attempt counts,
including an unavailable plugin or a failed transfer. An HTTP 429 does not use a
slot. The `Retry-After` header gives the wait in seconds for both limits.
System administrators are exempt. Organization administrators and other
Creators share the same rules. Read operations do not consume import slots.

SQLite holds a timestamp and the two numeric IDs per attempt across workers and
restarts. The next check removes entries at least an hour old. Limit warnings
include the IDs, route and retry time. Keep the manager accessible only to the
LAMB backend. The limit runs after HTTP request parsing, so also configure
request body limits on the reverse proxy.

## Database

SQLite with WAL mode (`data/library-manager.db`). Tables:

| Table | Purpose |
|-------|---------|
| `organizations` | Lightweight org records (LAMB is source of truth) |
| `libraries` | Named document repositories within organizations |
| `content_items` | Imported documents with status, metadata, permalinks |
| `content_images` | Extracted images linked to content items |
| `import_jobs` | Persistent job queue for async processing |
| `file_cleanup` | Pending file removals and short-lived completion receipts |

Alembic upgrades the database to the latest revision at startup, before any
worker can run. Stop the service and back up the entire `DATA_DIR`, including
content, SQLite files and sidecars, together before upgrading. Keep that copy
for rollback. Never point two versions at the same live directory.

- New databases get the tables above and an `alembic_version` marker.
- For pre-Alembic databases, startup checks the original keys, columns and
  constraints, adds missing ordinary indexes and stamps the baseline. Later
  revisions then run normally. Extra nullable columns and local tables such
  as older folder metadata are left alone. There is no folder API in 0.9.
- A different revision history, incomplete layout or broken references stop
  startup. Use the matching application version and investigate a separate
  copy. Never force a stamp. Restore both the database and content backup
  together if an upgrade must be reversed.

To develop a revision, work on an empty scratch database. Run these commands
from `library-manager/` with the development dependencies installed.

```sh
export DATA_DIR="$(mktemp -d)"
python -m alembic -c backend/alembic.ini upgrade head
# After changing the models, generate and review the proposed revision.
python -m alembic -c backend/alembic.ini revision --autogenerate -m "Describe the schema change"
python -m alembic -c backend/alembic.ini upgrade head
python -m alembic -c backend/alembic.ini check
```

The service and CLI use the same directory lock. SQLite batch operations run in
an explicit transaction. Foreign keys are checked before commit and enforced on
application connections. A downgrade that would drop a populated baseline is
refused.

## Deleting files

Deleting a library removes its database records and queues disk cleanup in the
same transaction. Access ends immediately. A library delete returns HTTP 202.
An item can finish inline on a request thread when its recorded size is at most
1 MiB, it is ready, it has at most 32 pages and 16 images, and the cleanup worker
is free. This preserves HTTP 200 on successful small deletes. Larger items,
unknown sizes and delayed cleanup return 202.

The response contains `cleanup_id` and `cleanup_status`. An authenticated caller
can read `GET /libraries/cleanup/{cleanup_id}` for `pending`, `retrying` or
`complete`. Duplicate requests during cleanup reuse the existing ticket. The
worker retries disk errors and resumes unfinished deletions on restart. A
library ID cannot be reused until its old files are gone. Completion clears
target identifiers and upload names. The remaining receipt expires after one
hour. Request and completion are logged separately.

On startup the manager also reports directories with no matching record or
cleanup ticket. Check the mounted database and backups before acting on that
warning. An orphaned directory alone does not establish that its contents were
intentionally deleted.
