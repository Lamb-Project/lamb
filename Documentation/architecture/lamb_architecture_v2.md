# LAMB Architecture Documentation v2

## Activity architecture in LAMB 0.9

Updated 15 December 2026. Start with [the LTI launch map](lti_landscape.md) for course configuration and [the activity module guide](activity_modules.md) for an executable example.

In 0.9, LAMB serves the student chat directly. The shared LTI router verifies a launch and resolves the activity key. The stored `activity_type` selects the installed module. The module handles teacher and learner launches and can supply its own API routes, storage and setup fields. Existing deployments should follow the [native chat upgrade procedure](../native-student-chat-upgrade.md).

| Layer | Responsibility |
| --- | --- |
| [Outer application](../../backend/main.py) | Startup, storage, Creator frontend and module browser builds |
| [LAMB application](../../backend/lamb/main.py) | Mounted at `/lamb`, including the common LTI router and module-specific APIs |
| [Activity registry](../../backend/lamb/modules/__init__.py) | Stable module names, one instance per module in each process |
| [Activity setup](../../frontend/module-chat/src/routes/setup/+page.svelte) | Teacher's organization, eligible kinds, assistant selection and declared fields |
| [Shared Markdown](../../frontend/chat-markdown/package.json) | Local package for rendering chat in the Creator and native applications |

### Earlier architecture reference

The sections below preserve the version 2.6 reference of 15 November 2026. Its Open WebUI topology, sign-in flow, group permissions and deployment instructions describe earlier releases. Use the linked 0.9 guides above for native deployments.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Architecture Principles](#2-architecture-principles)
3. [Dual API Architecture](#3-dual-api-architecture)
4. [Data Architecture](#4-data-architecture)
5. [Authentication & Authorization](#5-authentication--authorization)
6. [Completion Pipeline](#6-completion-pipeline)
7. [Organizations & Multi-Tenancy](#7-organizations--multi-tenancy)
8. [Feature Integration](#8-feature-integration)
9. [Frontend Architecture](#9-frontend-architecture)
10. [Development & Deployment](#10-development--deployment)
11. [Logging System](#11-logging-system)
12. [Quick Reference](#12-quick-reference)
13. [Security Summary](#13-security-summary)
14. [Troubleshooting](#14-troubleshooting)

---

## 1. System Overview

### 1.1 High-Level Architecture

LAMB is a distributed system for creating and managing AI learning assistants:

```
┌─────────────────────────────────────────────────────────────────┐
│                         LAMB Platform                            │
├─────────────────────────────────────────────────────────────────┤
│                                                                   │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐          │
│  │   Frontend   │  │   Backend    │  │  Open WebUI  │          │
│  │   (Svelte)   │◄─┤   (FastAPI)  │◄─┤   (Python)   │          │
│  │   :5173/     │  │   :9099      │  │   :8080      │          │
│  │   built SPA  │  │              │  │              │          │
│  └──────────────┘  └──────┬───────┘  └──────┬───────┘          │
│                            │                  │                  │
│                            ▼                  ▼                  │
│                    ┌──────────────┐  ┌──────────────┐          │
│                    │  Knowledge   │  │   ChromaDB   │          │
│                    │  Base Server │  │   (Vectors)  │          │
│                    │  :9090       │  │              │          │
│                    └──────────────┘  └──────────────┘          │
│                            │                                      │
│                            ▼                                      │
│                    ┌──────────────┐                              │
│                    │  LLM Provider│                              │
│                    │ OpenAI/Ollama│                              │
│                    └──────────────┘                              │
└─────────────────────────────────────────────────────────────────┘
```

### 1.2 Service Responsibilities

| Service | Purpose | Technology | Port |
|---------|---------|------------|------|
| **Frontend** | Creator UI, Admin panels | Svelte 5, SvelteKit | 5173 (dev) / served by backend |
| **Backend** | Core API, Completions | FastAPI, Python 3.11 | 9099 |
| **Open WebUI** | Chat UI, Model management | FastAPI, Python | 8080 |
| **KB Server** | Document processing, Vector search | FastAPI, ChromaDB | 9090 |

### 1.3 Technology Stack

**Backend:**
- Python 3.11+
- FastAPI (async API framework)
- SQLite with WAL mode
- ChromaDB (vector storage)

**Frontend:**
- Svelte 5 with SvelteKit
- TailwindCSS
- Axios for HTTP

**Infrastructure:**
- Docker & Docker Compose
- Caddy (reverse proxy)

---

## 2. Architecture Principles

### 2.1 Design Principles

1. **Privacy-First** — All data remains within institutional control
2. **Modular** — Components can be updated or replaced independently
3. **Extensible** — Plugin architecture for LLMs, prompts, and RAG
4. **Multi-Tenant** — Organizations isolated with independent configs
5. **Standards-Compliant** — OpenAI API compatibility, LTI 1.1
6. **Educator-Centric** — Non-technical users can create AI assistants

### 2.2 Key Patterns

| Pattern | Usage |
|---------|-------|
| **Layered Architecture** | Creator Interface → LAMB Core → Database |
| **Proxy Pattern** | Creator Interface proxies and enhances LAMB Core |
| **Plugin Architecture** | Dynamic loading of processors and connectors |
| **Repository Pattern** | Database managers encapsulate data access |
| **Service Layer** | Business logic separated from HTTP handlers |

---

## 3. Dual API Architecture

### 3.1 Two-Tier Design

LAMB uses a **dual API architecture** where the Creator Interface acts as an enhanced proxy to LAMB Core:

```
┌─────────────────────────────────────────────────────────────┐
│                    Frontend (Browser)                        │
└───────────────────────────┬─────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────┐
│         Creator Interface API (/creator)                     │
│                                                               │
│  • User authentication & session management                  │
│  • File operations (upload/download)                         │
│  • Enhanced request validation                               │
│  • Proxies requests with additional logic                    │
│                                                               │
│  Location: /backend/creator_interface/                       │
└───────────────────────────┬─────────────────────────────────┘
                            │ (Internal HTTP calls)
                            ▼
┌─────────────────────────────────────────────────────────────┐
│         LAMB Core API (/lamb/v1)                             │
│                                                               │
│  • Direct database access                                    │
│  • Core business logic                                       │
│  • Assistant, user, organization management                  │
│  • Completions processing                                    │
│                                                               │
│  Location: /backend/lamb/                                    │
└───────────────────────────┬─────────────────────────────────┘
                            │
                            ▼
                    ┌───────────────┐
                    │ LAMB Database │
                    └───────────────┘
```

**Why Dual API?**
- **Separation of Concerns** — User-facing logic (auth, file handling) separate from core
- **Flexibility** — Add Creator Interface features without modifying core
- **Security** — Additional validation layer before core operations
- **Evolution** — Maintain API stability while core evolves

### 3.2 Main Entry Point

**File:** `/backend/main.py`

**Mounts:**
- `/lamb` → LAMB Core API
- `/creator` → Creator Interface API
- `/static` → Static file serving
- `/{path:path}` → SPA catch-all (serves frontend)

**Key Root Endpoints:**
- `GET /v1/models` — List assistants as OpenAI models
- `POST /v1/chat/completions` — Generate completions
- `GET /status` — Health check
- `GET /openapi.json` — Full OpenAPI specification (all endpoints, schemas, and parameters)

### 3.3 LAMB Core Routers

| Router | Prefix | Purpose |
|--------|--------|---------|
| `lti_router` | `/v1/lti` | **Unified LTI** — multi-assistant activities (new) |
| `lti_users_router` | `/v1/lti_users` | Legacy student LTI (single assistant) |
| `simple_lti_router` | `/simple_lti` | Student LTI launch handling (stub) |
| `lti_creator_router` | `/v1/lti_creator` | LTI Creator launch (educators) |
| `completions_router` | `/v1/completions` | Completion generation |

### 3.4 Creator Interface Routers

See [Creator list queries](creator-list-queries.md) for authorization, filters, ordering and paginated responses.

| Router | Prefix | Purpose |
|--------|--------|---------|
| `assistant_router` | `/creator/assistant` | Assistant CRUD |
| `knowledges_router` | `/creator/knowledgebases` | KB operations |
| `organization_router` | `/creator/admin` | Org management |
| `analytics_router` | `/creator/analytics` | Chat analytics |
| `evaluaitor_router` | `/creator/rubrics` | Rubric management |
| `prompt_templates_router` | `/creator/prompt-templates` | Prompt templates |
| `aac_router` | `/creator/aac` | Agent-Assisted Creator (sessions, agent chat) |
| `test_router` | `/creator/assistant/{id}/tests` | Test scenarios, test runner, evaluations |

**Direct Endpoints in Creator Interface:**
- `POST /creator/login` — User login
- `POST /creator/signup` — User signup
- `GET /creator/user/current` — Current user info
- `GET /creator/owi-session` — Get OWI chat session token (for chat handoff)
- `POST /creator/files/upload` — File upload
- `GET /creator/admin/users` — List users (admin)

### 3.5 OWI Bridge Components (Chat Integration)

LAMB integrates with Open WebUI for **chat runtime only** through dedicated bridge classes in `/backend/lamb/owi_bridge/`. Authentication is handled natively by LAMB (see §5).

| Component | File | Purpose |
|-----------|------|---------|
| `OwiDatabaseManager` | `owi_database.py` | Direct database access to OWI SQLite |
| `OwiUserManager` | `owi_users.py` | Mirror user management (ensure exists, get chat handoff token) |
| `OwiGroupManager` | `owi_group.py` | Group operations for LTI access control |
| `OwiModelManager` | `owi_model.py` | Model (assistant) registration |

**Key Operations:**
- Ensure OWI mirror user exists when LAMB user is created (dummy password)
- Ensure OWI mirror user exists for LTI users (dummy password)
- Generate fresh OWI JWT for chat handoff (using dummy password, see §5.7)
- Create/update OWI groups for published assistants
- Register assistants as OWI models

> **Mirror Users:** Every LAMB user has a corresponding "mirror" record in OWI's `user` and `auth` tables. These mirror users have a LAMB-generated dummy password that is never exposed to humans. The dummy password exists solely so LAMB can programmatically obtain OWI JWTs when redirecting users to OWI for chat.

> **Security Note:** OWI router endpoints (`/v1/OWI/*`) were removed (Dec 2025) for security. OWI operations are now internal service classes only.

---

## 4. Data Architecture

### 4.1 Database Overview

| Database | File | Purpose |
|----------|------|---------|
| **LAMB DB** | `$LAMB_DB_PATH/lamb_v4.db` | Assistants, users, orgs |
| **OWI DB** | `$OWI_DATA_PATH/webui.db` | Chat history, mirror users, groups, models |
| **ChromaDB** | `$OWI_DATA_PATH/vector_db/` | KB document vectors |

### 4.2 LAMB Database Tables

| Table | Purpose | Key Fields |
|-------|---------|------------|
| `organizations` | Organization/tenant records | id, slug, name, config (JSON), is_system |
| `organization_roles` | User-organization membership | organization_id, user_id, role |
| `Creator_users` | User accounts | email, name, user_type, organization_id, enabled, auth_provider, lti_user_id, password_hash, role |
| `assistants` | Assistant definitions | name, owner, system_prompt, metadata*, published |
| `assistant_shares` | Assistant sharing records | assistant_id, shared_with_user_id |
| `kb_registry` | Knowledge Base metadata | kb_id, owner_user_id, is_shared |
| `lti_users` | LTI launch user mappings | assistant_id, user_email |
| `lti_creator_keys` | LTI Creator OAuth credentials | organization_id, consumer_key, consumer_secret |
| `shared_prompt_templates` | Reusable prompt templates | name, template, organization_id |
| `usage_logs` | Usage tracking and analytics | organization_id, assistant_id, usage_data (JSON) |

> **Note:** The `assistants.metadata` field is stored in the `api_callback` column (legacy naming).

### 4.3 Field Mapping Gotcha

**Critical:** The `assistants` table has a field mapping that can confuse developers:

| Application Code | Database Column | Why |
|-----------------|-----------------|-----|
| `assistant.metadata` | `api_callback` | Legacy naming, avoids schema migration |

The `pre_retrieval_endpoint`, `post_retrieval_endpoint`, and `RAG_endpoint` columns are **DEPRECATED** and always empty.

### 4.4 Key JSON Structures

**Organization Config:**
```json
{
  "version": "1.0",
  "setups": {
    "default": {
      "providers": {
        "openai": {
          "enabled": true,
          "api_key": "sk-...",
          "default_model": "gpt-4o-mini",
          "models": ["gpt-4o", "gpt-4o-mini"]
        },
        "ollama": {
          "enabled": true,
          "base_url": "http://localhost:11434",
          "models": ["llama3.1:latest"]
        }
      },
      "global_default_model": {"provider": "openai", "model": "gpt-4o"},
      "small_fast_model": {"provider": "openai", "model": "gpt-4o-mini"}
    }
  },
  "kb_server": {"url": "http://localhost:9090", "api_key": "..."},
  "features": {
    "signup_enabled": false,
    "signup_key": "org-signup-key",
    "sharing_enabled": true
  }
}
```

**Assistant Metadata:**
```json
{
  "connector": "openai",
  "llm": "gpt-4o-mini",
  "prompt_processor": "simple_augment",
  "rag_processor": "simple_rag",
  "capabilities": {"vision": true}
}
```

### 4.5 Open WebUI Tables (Key)

| Table | Purpose |
|-------|---------|
| `user` | End-user accounts (username, role, api_key) |
| `auth` | Mirror user passwords (dummy, LAMB-managed) and sessions |
| `model` | LLM models (published assistants use ID: `lamb_assistant.{id}`) |
| `group` | User groups for access control |
| `chat` | Chat history with JSON messages |

---

## 5. Authentication & Authorization

### 5.1 Authentication Flow

LAMB handles authentication natively. Passwords are stored in LAMB's own database and JWT tokens are issued by LAMB. Open WebUI is **not involved** in Creator Interface authentication.

```
┌─────────┐   POST /creator/login    ┌──────────────┐   Verify     ┌──────────┐
│ Browser │ ────────────────────────►│   Creator    │ ────────────►│ LAMB DB  │
│         │   email + password       │  Interface   │  password    │          │
└─────────┘                          └──────────────┘  (bcrypt)    └──────────┘
     ▲                                      │
     │                                      │
     │      200 OK {token, user_type}       │
     │◄─────────────────────────────────────┤
     │                              LAMB-issued JWT
     │                                      │
     │  Subsequent: Authorization: Bearer   │
     ├─────────────────────────────────────►│
```

**User Types:**
- `creator` — Full access to creator interface
- `lti_creator` — Creator user authenticated via LTI (same permissions as creator, password cannot be changed; can be promoted to org admin by a system admin)
- `end_user` — Redirected to Open WebUI only (no creator access)

**Auth Providers:**
- `password` — Standard email/password authentication (default)
- `lti_creator` — LTI-based authentication for creator users

### 5.2 AuthContext — Centralized Auth Manager

Since v2.5, all authentication and authorization is handled by a single `AuthContext` object, built once per request via FastAPI `Depends()`. This replaces the previous pattern where each endpoint manually extracted tokens, looked up users, and checked permissions inline.

**File:** `backend/lamb/auth_context.py`

```python
@dataclass
class AuthContext:
    # Identity (always loaded)
    user: dict              # Creator_users row (id, email, name, ...)
    token_payload: dict     # Raw JWT claims (sub, email, role, exp, iat)

    # Roles (always loaded)
    is_system_admin: bool          # role == "admin" in JWT
    organization_role: str | None  # "owner" | "admin" | "member" | None
    is_org_admin: bool             # organization_role in ("owner", "admin")

    # Organization (always loaded)
    organization: dict    # Full org dict (id, name, slug, config, ...)
    features: dict        # Org feature flags (sharing_enabled, rag_enabled, ...)

    # Resource access checkers (on-demand, query DB when called)
    def can_access_assistant(self, assistant_id) -> str    # "owner"|"org_admin"|"shared"|"none"
    def can_modify_assistant(self, assistant_id) -> bool   # owner or system admin only
    def can_access_kb(self, kb_id) -> str                  # "owner"|"shared"|"none"

    # Guard methods (raise HTTPException on denial)
    def require_system_admin(self)
    def require_org_admin(self)
    def require_assistant_access(self, assistant_id, level="any")
    def require_kb_access(self, kb_id, level="any")

    # Serialization for logging/debugging
    def to_dict(self) -> dict
```

**Three dependency functions** replace all previous auth patterns:

| Dependency | Use Case |
|---|---|
| `get_auth_context` | Standard auth — most endpoints |
| `get_optional_auth_context` | Endpoints that work with or without auth (e.g., `/completions/list`) |
| `require_admin` | Admin-only shortcut |

**Authentication flow (per request, ~3ms):**
1. Extract `Bearer` token from `Authorization` header
2. Decode LAMB JWT (fallback: OWI `get_user_auth` for backward compat)
3. Look up user in `Creator_users` by email
4. Load organization and org role from DB
5. Parse org feature flags from config
6. Return populated `AuthContext`

> **No OWI dependency:** Token validation is entirely within LAMB. OWI fallback exists only for backward compatibility during migration (#265) and will be removed.

### 5.3 Authorization Levels

**System Roles:**
| Role | `AuthContext` property | Scope |
|------|---|---|
| System Admin | `is_system_admin = True` | Full access to all orgs and resources |
| Org Admin | `is_org_admin = True` | Manage settings and members **within own org** |
| Org Member | `organization_role = "member"` | Create assistants and KBs within org |

**Organization Roles (in `organization_roles` table):**
| Role | Permissions |
|------|-------------|
| `owner` | Full control over organization (is_org_admin = True) |
| `admin` | Manage settings and members (is_org_admin = True) |
| `member` | Create assistants within org |

### 5.4 Resource-Level Access Control

The `AuthContext` enforces resource access with org-scoping built in:

**Assistant access (`can_access_assistant`):**
| Check | Returns | Allows modify/delete? |
|---|---|---|
| User is the owner (`assistant.owner == user.email`) | `"owner"` | Yes |
| User is system admin | `"org_admin"` | Yes (system admin only) |
| User is org admin **of the same org** as the assistant | `"org_admin"` | No (read-only for org admin) |
| Assistant is shared with user, or same org member | `"shared"` | No |
| None of the above | `"none"` | No |

**Key design: org-scoped checks.** An org admin of Org A **cannot** access assistants belonging to Org B. The check at line 104 of `auth_context.py` enforces this:
```python
if self.is_org_admin and assistant.get("organization_id") == self.organization.get("id"):
    return "org_admin"
```

**KB access (`can_access_kb`):**
- Delegates to `database_manager.user_can_access_kb()` which checks ownership and sharing
- System admin override: always gets `"owner"` level

**Guard methods** raise `HTTPException` immediately:
```python
auth.require_system_admin()                           # 403 if not system admin
auth.require_org_admin()                              # 403 if not org admin or system admin
auth.require_assistant_access(id, level="owner")      # 404 if not found, 403 if not owner
auth.require_assistant_access(id, level="owner_or_admin")  # 403 if not owner or org admin
```

### 5.5 API Key Authentication

For `/v1/chat/completions` and `/v1/models`:
- Uses `LAMB_BEARER_TOKEN` environment variable
- Format: `Authorization: Bearer {LAMB_BEARER_TOKEN}`
- Default: `0p3n-w3bu!` (change in production!)

### 5.6 Security Considerations

**Password Storage:**
- Passwords stored in LAMB `Creator_users.password_hash` column
- Hashed with bcrypt (cost factor 12)
- OWI mirror users have dummy passwords (known to LAMB, never exposed to humans)
- LTI users have dummy passwords (no password-based login)

**JWT Tokens:**
- Generated by LAMB on successful login
- Validated by LAMB using JWT signature verification (no database round-trip per request)
- Include user ID/email and expiration
- A separate OWI JWT is obtained on-demand for chat handoff only (see §5.7)

**API Security:**
- `LAMB_BEARER_TOKEN` for completion endpoints
- LAMB-issued JWT tokens for creator interface endpoints
- Organization isolation enforced at data layer

### 5.7 Error Handling

**Standard Error Response:**
```json
{
  "detail": "Human-readable error message"
}
```

**Common Status Codes:**

| Code | Meaning | Example |
|------|---------|---------|
| 401 | Unauthorized | Missing or invalid token |
| 403 | Forbidden | User doesn't have permission |
| 404 | Not Found | Resource doesn't exist |
| 409 | Conflict | Duplicate resource (e.g., assistant name) |
| 422 | Unprocessable | Invalid request data |
| 500 | Server Error | Internal error |

### 5.8 Chat Handoff to Open WebUI

When a user needs to access the OWI chat interface (e.g., "Try assistant", LTI student launch, instructor "Open Chat"), LAMB provides an OWI-compatible JWT. This is the **only** remaining interaction with OWI's authentication system.

```
┌─────────────┐  GET /creator/owi-session  ┌──────────────┐
│  Frontend   │ ──────────────────────────►│   Creator    │
│ (LAMB JWT)  │   Authorization: Bearer    │  Interface   │
└─────────────┘                            └──────┬───────┘
       ▲                                          │
       │                                          ▼
       │                                   ┌──────────────┐
       │                                   │  OWI Bridge   │
       │                                   │               │
       │                                   │ 1. Ensure     │
       │                                   │    mirror     │
       │                                   │    user       │
       │                                   │    exists     │
       │                                   │               │
       │                                   │ 2. Call OWI   │
       │                                   │    signin     │
       │                                   │    with dummy │
       │                                   │    password   │
       │                                   └──────┬───────┘
       │                                          │
       │          {owi_token, owi_url}             │
       │◄─────────────────────────────────────────┘
       │
       ▼
  Open OWI with owi_token
```

**Frontend behavior:**
- Stores and manages **one token** day-to-day — the LAMB JWT
- Requests an OWI token on-demand via `GET /creator/owi-session` only when navigating to chat
- The OWI token is short-lived and not persisted

**LTI student flows:**
- Continue using server-side redirects (LAMB generates OWI token and redirects directly)
- Students never interact with the Creator Interface or LAMB JWTs

### 5.9 Password Migration from OWI

A one-time migration copies existing bcrypt password hashes from OWI's `auth` table into `Creator_users.password_hash`. The migration:

1. Runs automatically in `database_manager.py` → `run_migrations()` on backend startup
2. Only processes users with `auth_provider='password'` and empty `password_hash`
3. Copies the bcrypt hash as-is (same format, same cost factor — transparent to users)
4. After migration, OWI mirror users' passwords are replaced with LAMB-generated dummy passwords

**After migration:**
- New user creation writes the real bcrypt hash to `Creator_users.password_hash` and a dummy password to the OWI mirror user
- Password changes update `Creator_users.password_hash` only; the OWI dummy password is unchanged
- LTI users already have dummy passwords — no change for them

---

## 6. Completion Pipeline

### 6.1 Request Flow

```
POST /v1/chat/completions
        │
        ▼
┌───────────────────────────────────────────────────────────────────┐
│ 1. Validate API key                                               │
│ 2. Load assistant from database                                   │
│ 3. Parse plugin config from assistant.metadata                    │
│ 4. Load plugins (RAG, PPS, Connector)                            │
└───────────────────────────────────────────────────────────────────┘
        │
        ▼
┌───────────────┐    ┌───────────────┐    ┌───────────────┐
│ RAG Processor │───►│ Prompt        │───►│  Connector    │
│               │    │ Processor     │    │               │
│ Query KB      │    │ Augment msgs  │    │ Call LLM      │
└───────────────┘    └───────────────┘    └───────────────┘
                                                  │
                                                  ▼
                                          ┌───────────────┐
                                          │ LLM Provider  │
                                          │ (OpenAI/etc)  │
                                          └───────────────┘
                                                  │
                                                  ▼
                                          Stream/Return Response
```

### 6.1a The system prompt of a conversation and prompt filters (0.9)

Since 0.9 (#553, #555) an assistant's system prompt is settled once per conversation, before the RAG processor and the prompt processor run, and reused on every later message. Teachers' guide: [Give each conversation its own values with prompt filters](https://lamb-project.org/en/guides/0.9/prompt-filters/).

- **Definition.** Filters are stored in the assistant's metadata as `prompt_filters`: `{"version": 1, "items": [{"id", "type", "enabled", "target", "run_on", "options"}]}`, at most 20 items, each with a stable id. In 0.9 the only type is `random` (`{{RANDOM:min-max}}`, inclusive whole numbers from `secrets.randbelow`, at most 100 markers, bounds within ±10^12, system prompt up to 100,000 characters), with target `system_prompt` and run_on `conversation_start`. The definition is validated when an assistant is saved (`lamb_classes.py`, `creator_interface/assistant_router.py`); an enabled filter with a marker it cannot read refuses the save.
- **Applying them.** `backend/lamb/completions/prompt_filters.py` holds the registry (`REGISTRY`) and runs the enabled items in order on the system prompt (`run_filters`). It knows nothing about the conversation: it receives the text and the item's options.
- **Keeping the result.** `backend/lamb/completions/conversation_state.py` (`prepare_assistant`, `resolve`) stores the settled system prompt in `prompt_filter_states`, keyed by conversation and assistant, and checks the owner on every message. Three sources of conversations: the student chat of Open WebUI (the table lives in Open WebUI's database, with triggers for deletion, copies and shares; the conversation is identified through Open WebUI's inlet hook, `backend/main.py`, `conversation_inlet`, which seals user, chat and assistant into `lamb_conversation`, `completions/conversation_bridge.py`), LAMB's own conversations (`lamb_chats`, `conversation_id`), and API callers that hold the settled prompt themselves (`return_prompt_context`, `prompt_context`). A continuation with no stored prompt is refused (409); values are never drawn again in the middle of a conversation. Test runs and debug calls settle a fresh prompt each time.
- **Adding a filter type.** Add a function `(text, options) -> text` to `REGISTRY`, its validation in `validate_definition`, its interface in the assistant form (`frontend/svelte-app/src/lib/components/assistants/`, locale keys `assistants.form.filters`), and its flags in the CLI (`lamb-cli/src/lamb_cli/prompt_filters.py`) and the LEGATUS shell (`backend/lamb/aac/liteshell/prompt_filters.py`). A filter that needs the conversation or the student (the Notepad of #581, the discussion in #582) needs `run_filters` to receive that context first.

### 6.2 Plugin Processing Stages

| Stage | Plugin Type | Purpose |
|-------|-------------|---------|
| 1. Before | RAG Processor | Query KB, get context |
| 2. Before | Prompt Processor | Transform/augment messages |
| 3. Execute | Connector | Call LLM provider |
| 4. After | (Optional) | Post-processing, logging |

### 6.3 Organization Config Resolution

When resolving LLM configuration:
1. **Explicit** in request → use that
2. **Assistant metadata** → use that
3. **Organization global_default_model** → use that
4. **Provider default_model** → use that
5. **First available model** → use that

```python
class OrganizationConfigResolver:
    def get_provider_config(self, provider_name: str) -> Dict
    def get_global_default_model_config(self) -> Dict
    def get_small_fast_model_config(self) -> Dict
    def get_kb_server_config(self) -> Dict
```

### 6.4 Plugin System

**Plugin Types & Locations:**

| Type | Directory | Function Name |
|------|-----------|---------------|
| Prompt Processor | `lamb/completions/pps/` | `prompt_processor()` |
| Connector | `lamb/completions/connectors/` | `llm_connect()` |
| RAG Processor | `lamb/completions/rag/` | `rag_processor()` |

**Available Plugins:**

| Prompt Processors | Connectors | RAG Processors |
|-------------------|------------|----------------|
| `simple_augment` | `openai` | `simple_rag` |
| | `ollama` | `single_file_rag` |
| | `anthropic` | `no_rag` |
| | `banana_img`* | |
| | `bypass` | |

> *`banana_img` uses Google Gen AI (Gemini) for image generation with intelligent routing (title requests → GPT-4o-mini, image requests → Gemini).

**Creating a Custom Plugin:**

1. Create file in appropriate directory (e.g., `lamb/completions/pps/my_pps.py`)
2. Implement required function signature:

```python
# Prompt Processor
def prompt_processor(request: Dict, assistant=None, rag_context=None) -> List[Dict]:
    messages = []
    # ... transform messages
    return messages

# Connector
async def llm_connect(messages: list, stream: bool, body: Dict, 
                      llm: str, assistant_owner: str):
    # ... call LLM
    return response  # or async generator if streaming

# RAG Processor
def rag_processor(messages: List[Dict], assistant=None) -> Dict:
    # ... query KB
    return {"context": "...", "sources": [...]}
```

3. Plugin is auto-loaded at runtime — no registration needed
4. Configure assistant metadata to use it

### 6.5 Connection Pooling

LLM connectors use **shared HTTP client pools** to avoid creating new TCP connections on every request. Without pooling, concurrent users exhaust OS-level connection resources and the system becomes unresponsive.

**OpenAI Connector** (`openai.py`):
- Shared `AsyncOpenAI` clients cached by `(api_key, base_url)`
- A single client is created on the first request for each credential pair and reused for all subsequent requests
- Explicit timeouts configured via environment variables

**Ollama Connector** (`ollama.py`):
- Shared `aiohttp.ClientSession` instances cached by `base_url`
- Each session uses a `TCPConnector` with configurable connection limits and keepalive
- Sessions are recreated transparently if closed

**Configuration** (via `backend/.env`):

| Variable | Purpose | Default |
|----------|---------|---------|
| `LLM_REQUEST_TIMEOUT` | Total request timeout for OpenAI calls (seconds) | `120` |
| `LLM_CONNECT_TIMEOUT` | TCP connection establishment timeout (seconds) | `10` |
| `LLM_MAX_CONNECTIONS` | Max concurrent connections per client pool | `50` |
| `OLLAMA_REQUEST_TIMEOUT` | Total request timeout for Ollama calls (seconds) | `120` |

> **Performance:** With connection pooling and a single uvicorn worker, the system handles 50+ concurrent users at 100% success rate with a median response time under 5 seconds against real OpenAI models.

### 6.6 Streaming Responses

For streaming completions (`"stream": true`), responses use Server-Sent Events (SSE):

```
data: {"id":"chatcmpl-123","object":"chat.completion.chunk","created":1678886400,"model":"lamb_assistant.1","choices":[{"index":0,"delta":{"role":"assistant"},"finish_reason":null}]}

data: {"id":"chatcmpl-123","object":"chat.completion.chunk","created":1678886400,"model":"lamb_assistant.1","choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}

data: {"id":"chatcmpl-123","object":"chat.completion.chunk","created":1678886400,"model":"lamb_assistant.1","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}

data: [DONE]
```

**Content-Type:** `text/event-stream`

### 6.7 Multimodal Support

LAMB supports images via OpenAI's vision API format:

```json
{
  "messages": [{
    "role": "user",
    "content": [
      {"type": "text", "text": "What's in this image?"},
      {"type": "image_url", "image_url": {"url": "https://..."}}
    ]
  }]
}
```

**Requirements:**
- Assistant must have `capabilities.vision = true` in metadata
- Supported formats: JPEG, PNG, GIF, WebP
- Supported sources: HTTP URLs, Base64 data URLs

---

## 7. Organizations & Multi-Tenancy

### 7.1 Organization Structure

```
System Organization (slug: "system", is_system: true)
    │
    ├── Organization A (slug: "engineering")
    │   ├── Users (with roles: owner, admin, member)
    │   ├── Assistants
    │   └── Knowledge Bases
    │
    └── Organization B (slug: "physics")
        ├── Users
        ├── Assistants
        └── Knowledge Bases
```

**Isolation:**
- Each org has independent LLM provider configs
- Users belong to one organization
- Assistants and KBs scoped to organization
- Signup keys are org-specific

### 7.2 System Organization

The "system" organization is special:
- `is_system = true`
- Cannot be deleted
- Fallback configuration source
- System admins are members with admin role

### 7.3 Organization Creation

Organizations can be created with or without an admin:

1. System admin creates org via `/creator/admin/organizations/enhanced`
2. **With admin:** A user from the system org is moved to the new org and assigned the admin role
3. **Without admin:** Org is created with no admin; a system admin can promote a member later via the Members panel

### 7.4 Organization Signup Flow

1. Admin creates org with `signup_enabled: true` and `signup_key`
2. User enters email, name, password, and signup key
3. System matches key to organization
4. User created in that org with "member" role

### 7.5 Key Organization APIs

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/creator/admin/organizations` | List organizations |
| POST | `/creator/admin/organizations/enhanced` | Create org (admin optional) |
| PUT | `/creator/admin/organizations/{slug}/config` | Update config |
| PUT | `/creator/admin/organizations/{slug}/members/{user_id}/role` | Promote/demote member (sys admin only) |
| GET | `/lamb/v1/organizations/{slug}/members` | List members |

---

## 8. Feature Integration

### 8.1 Knowledge Base System

**Architecture:**
```
Frontend → Creator Interface → KB Server → ChromaDB
```

**Key Operations:**
1. **Create:** `POST /creator/knowledgebases/create`
2. **Upload:** `POST /creator/knowledgebases/{id}/upload`
3. **Query:** `GET /creator/knowledgebases/{id}/query`

**Collection Naming:** `{org_slug}_{user_email}_{collection_name}`

**KB Sharing:**
- Toggle `is_shared` to share with organization
- Shared KBs visible to all org members (read-only)
- Protection prevents unsharing when KB is in use by other users' assistants

**RAG Integration:**
- Assistant references KB IDs in `RAG_collections`
- RAG processor queries KBs during completion
- Context injected into system prompt

### 8.2 LTI Integration

> For 0.9 see [LTI routing by role and version](lti_landscape.md). The following diagrams include the earlier chat backend.

LAMB supports three types of LTI integration:
1. **Unified LTI** — Multi-assistant activities configured by instructors (recommended, new in v2.2)
2. **Legacy Student LTI** — Students access a single published assistant via LTI
3. **LTI Creator** — Educators access the Creator Interface via LTI (new in v2.1)

> Full design details (`lti_landscape.md`, `projects/lti_unified_activity_design.md`) live in the private enterprise repository.

#### 8.2.1 Unified LTI (Multi-Assistant Activities) — Recommended

**Purpose:** One LTI tool for the entire LAMB instance. Instructors configure which published assistants are available per activity. Students see multiple assistants in one activity. Instructors get a **dashboard** with usage stats and optional chat transcript review.

**Global credentials:** Set via `LTI_GLOBAL_CONSUMER_KEY`/`LTI_GLOBAL_SECRET` in `.env`, or overridden by admin via the database.

**Launch Flow:**
```
User clicks LTI link in LMS
    → LMS sends OAuth 1.0 signed POST to /lamb/v1/lti/launch
    → LAMB validates signature with global key/secret
    → LAMB checks resource_link_id:
        │
        ├── Activity NOT configured:
        │     ├── Instructor with an LTI creator account → Setup page
        │     │     (organization when the instructor has several, or add one
        │     │      with a creator code; then the kinds of activity that can be
        │     │      created there; pick assistants, name, chat visibility option)
        │     │     → First instructor becomes OWNER
        │     │     → Redirect to Instructor Dashboard
        │     ├── Instructor without an LTI creator account → Creator-code page (0.9, §8.2.4)
        │     │     → valid code: LTI creator account in the code's organization
        │     │     → LAMB Creator, same window, with the way back to this activity
        │     └── Student → "Not set up yet" waiting page
        │
        └── Activity IS configured:
              ├── Instructor → INSTRUCTOR DASHBOARD
              │     (stats, student access log, chat transcripts if enabled)
              │     • [Open Chat] → OWI redirect
              │     • [Manage Assistants] → reconfigure (owner only)
              │
              └── Student:
                    └── Direct OWI redirect (identity from LMS via LTI)
```

**Key Endpoints:**
- `POST /lamb/v1/lti/launch` — Main LTI entry point (routes to setup, dashboard, or OWI)
- `GET /lamb/v1/lti/setup` — Instructor setup page (first-time or reconfigure)
- `POST /lamb/v1/lti/configure` — Save activity configuration
- `GET /lamb/v1/lti/dashboard` — Instructor dashboard (HTML) with AJAX data endpoints:
  - `GET /dashboard/stats`, `/dashboard/students`, `/dashboard/chats`, `/dashboard/chats/{id}`
- `GET /lamb/v1/lti/enter-chat` — Dashboard → OWI redirect for instructors
- `GET /lamb/v1/lti/info` — LTI tool configuration info
- `GET`/`POST /lamb/v1/lti/onboarding`, `POST /lamb/v1/lti/creator-session`, `GET /lamb/v1/lti/return` — creator codes and the way between the activity and LAMB Creator (0.9, §8.2.4)

> Since 0.9 the same activity endpoint also accepts **LTI 1.3** launches (`/lamb/v1/lti/login`, `/lamb/v1/lti/launch`, `/lamb/v1/lti/jwks`; platforms are registered by the system administrator and enabled per organization). The flow below the signature check is the one drawn above. LTI 1.3 is described in the 0.9 release notes on [lamb-project.org](https://lamb-project.org/en/releases/0.9/), not yet in this document.

**Key Design Decisions:**
- Activities are bound to one organization (no cross-org mixing)
- **Who an instructor is (0.9):** every LTI endpoint identifies the instructor in one way, `LtiActivityManager.identify_instructor(lms_user_id, lms_instance)`. Identity is the LMS user: the user id together with the LMS installation, because every LMS numbers its own users, and it is the same on LTI 1.1 and on LTI 1.3 (see the next point). The email a launch carries identifies nobody: it changes with the LMS's privacy settings and is a statement by the LMS, not a proof. Only LTI creator accounts (`auth_provider = 'lti_creator'`) take part: an account that signs in with a password is not matched, not linked and not listed, so the system organization, which has no LTI creator accounts, never appears in an LTI flow. The owner of an activity is recognised the same way (`determine_is_owner`): the launch identifies the account that set the activity up.
- **One installation on both LTI versions (0.9, #579):** for LAMB an LMS is the same installation on LTI 1.1 and on LTI 1.3. When the administrator of the LMS changes the LAMB tool from one version to the other, in either direction, or uses both at once, every teacher, student and activity is the same one. The installation is what the LMS calls itself: `tool_consumer_instance_guid` on LTI 1.1, `tool_platform.guid` on LTI 1.3 (Moodle sends the same value in both, as it does for the user, the activity, the course and the login name). A registration records it on its first launch and keeps it (`lti13_registrations.installation`); the system administrator can declare it instead. A name already held by a platform with another issuer is not taken: that platform is known by its issuer, as is one that sends no name. The user and the course keep the identifiers the LMS gives them. An LTI 1.3 session carries, in place of the installation's name, a handle (`lti13_i_…`) that names the registration and the deployment it came through: tokens made from the launch are tied to them, and the accounts and organizations the session may reach are those of the registration. An activity keeps the key it was created with (the LMS's identifier when first set up on LTI 1.1, an opaque `lti13_r_…` key when first set up on LTI 1.3) and a launch of either version finds it (`Store.activity_key`, `Store.legacy_activity_key`). An activity from before installations were recorded (LAMB 0.8) is taken by an LTI 1.3 platform only when LAMB has seen that installation on LTI 1.1 or the administrator declared it. A learner's grade returns through the service of their most recent launch: the LTI 1.3 grade service, or Basic Outcomes. Since LTI 1.1 stays open for an installation that also uses LTI 1.3, the limit of the LTI 1.1 shared secret (§8.2.4) applies to that installation too. The organization's Creator tool and the publication of one assistant keep their LTI 1.1 addresses; on LTI 1.3 they go through the unified launch, named by custom parameters of the LMS tool: `lamb_tool=creator` with `organization=SLUG`, or `lamb_tool=assistant` with `assistant=KEY` (the publication's consumer name) (#590, `backend/lamb/lti13_entries.py`). The account and the student are those of LTI 1.1 (`lti_creator_router.creator_redirect`, `lti_users_router.open_published_assistant`); the registration must list the organization; LAMB Creator opens for instructor roles only.
- **Kinds of activity on offer (0.9):** once the organization is chosen, the setup page shows only the kinds this instructor can create there, and hides the rest. Each module answers through `ActivityModule.unavailable_reason(organization_id, assistants, teacher_email)`: a chat needs a published assistant the instructor can offer in that organization (own or shared), Supervised Assessment needs one with a rubric, LLM access the organization's setup plus room in the instructor's token allowance for the smallest activity the organization's policy accepts (`TokenDealerService.can_create_activity`; the allowance is read for the email the LMS sends). `GET /lamb/v1/lti/setup/info` returns the list per organization as `org_modules` and describes in `modules` only kinds offered somewhere; `POST /lamb/v1/lti/configure` refuses a new activity of a kind that is not offered. Where nothing can be created yet the page says so and points to LAMB Creator.
- **Activity ownership:** first instructor to configure = owner (can manage assistants for the activity; chat visibility is fixed at creation time)
- **Instructor dashboard:** any instructor sees stats; only owner can reconfigure
- **Chat visibility:** opt-in per activity at creation; when enabled, instructors see student conversations with real names from the LMS. LMS privacy settings control what identity data is passed to LAMB.
- Student identity is per `resource_link_id` (each LTI placement = separate identity)
- Org admins can manage activities: `GET/PUT /creator/admin/lti-activities`
- Global credentials managed by system admin: `GET/PUT /creator/admin/lti-global-config`

**Database Tables:**
- `lti_global_config` — Global consumer key/secret (singleton)
- `lti_activities` — Activity records (resource_link_id → org, OWI group, **owner**, **chat_visibility_enabled**)
- `lti_activity_assistants` — Junction: assistants per activity
- `lti_activity_users` — Student access tracking (**owi_user_id**, **last_access_at**, **access_count**, `consent_given_at` kept for backward compat, no longer written)
- `lti_identity_links` — Maps LMS identities to LTI creator accounts (a link to an account with a password, made by versions before 0.9, is ignored)

#### 8.2.2 Legacy Student LTI (Single Published Assistant)

> **Note:** This is the older approach. Consider using Unified LTI (§8.2.1) for new deployments.

**Publishing Flow:**
```
Creator publishes assistant
    → Create OWI Group
    → Register as OWI Model
    → Generate LTI consumer key/secret
    → Return LTI launch URL
```

**LTI Launch Flow (Legacy):**
```
Student clicks LTI link in LMS
    → LMS sends OAuth-signed POST
    → LAMB validates signature
    → Ensure OWI mirror user exists (dummy password)
    → Add user to assistant's group
    → Generate OWI JWT (via dummy password)
    → Redirect to OWI chat
```

**Key Endpoints:**
- `POST /lamb/v1/lti_users/lti` — Student LTI launch handler

**LTI Parameters Extracted:**
- `ext_user_username` / `user_id` — Username for email generation
- `oauth_consumer_key` — Published assistant name (identifies the assistant)
- Uses global `LTI_SECRET` env var for OAuth validation

#### 8.2.3 LTI Creator (Creator Interface Access)

**Purpose:** Allow educators to access the LAMB Creator Interface directly from their LMS without separate login credentials.

**Setup Flow:**
```
1. Organization admin configures LTI Creator in org settings
    → Sets OAuth consumer key (format: {org_id}_{custom_name})
    → Sets OAuth consumer secret
2. Admin configures LTI activity in LMS with these credentials
3. Educators click LTI link → land in Creator Interface
```

**LTI Creator Launch Flow:**
```
Educator clicks LTI link in LMS
    → LMS sends OAuth 1.0 signed POST to /lamb/v1/lti_creator/launch
    → LAMB validates OAuth signature
    → Extract organization from consumer key prefix
    → Identify user by LMS user_id (stable across sessions)
    → Create LTI creator user if first launch (or fetch existing)
    → Ensure OWI mirror user exists (dummy password)
    → Generate LAMB JWT token
    → Redirect to Creator Interface with token in URL
    → Frontend stores LAMB token and authenticates user
```

**Key Endpoints:**
- `POST /lamb/v1/lti_creator/launch` — LTI Creator launch handler
- `GET /lamb/v1/lti_creator/info` — LTI Creator configuration info

**LTI Creator User Characteristics:**
| Attribute | Value |
|-----------|-------|
| `user_type` | `creator` |
| `auth_provider` | `lti_creator` |
| `organization_role` | `member` (default; can be promoted to admin by a system admin) |
| Password changeable | No (random password, unused) |
| Can share assistants | Yes (same as regular creator) |
| Can create KBs | Yes |
| Can publish assistants | Yes |

**User Identification:**
- Users identified by `lti_user_id` from LMS (stable across launches)
- Email format: `lti_creator_{org_slug}_{lti_user_id}@lamb-lti.local`
- Same user can launch from different LTI consumer instances

**Organization Admin Configuration:**
```json
{
  "lti_creator": {
    "oauth_consumer_key": "2_my_lti_creator",
    "oauth_consumer_secret": "secret123"
  }
}
```

**Database Tables:**
- `lti_creator_keys` — Stores OAuth credentials per organization
- `Creator_users.lti_user_id` — LMS user identifier
- `Creator_users.auth_provider` — Set to `lti_creator`

#### 8.2.4 Creator Codes (Instructor Self-Service Onboarding, new in 0.9)

**Purpose:** An instructor who opens a unified LTI activity (§8.2.1) and has no LAMB Creator account can create one without an administrator doing it by hand. An organization admin creates **creator codes** and hands them out; the instructor enters one on the page the launch returns and becomes a creator, never an admin, in that one organization. Code: `backend/lamb/lti_onboarding.py`, `backend/lamb/lti_router.py`, `backend/creator_interface/lti_onboarding_router.py`; admin screen `frontend/svelte-app/src/lib/components/admin/OrgCreatorCodes.svelte` (Org Admin → Settings → LTI Creator).

Step-by-step guide for administrators and teachers, with screenshots: [Give teachers their account with a creator code](https://lamb-project.org/en/guides/0.9/creator-codes/).

This is separate from the LTI Creator tool (§8.2.3), which gives an account to whoever opens that tool from the LMS, and from the organization signup key, which belongs to the web sign-up form and is refused here.

**Flow:**
```
Instructor launches an activity, no Creator account
    → LAMB verifies the launch (LTI 1.1 signature or LTI 1.3 id_token) and the instructor role
    → returns the creator-code page with a signed ticket
        (15 minutes, this launch and this purpose only)
    → instructor posts the code with the ticket: POST /lamb/v1/lti/onboarding
        ├── refused → same page with a message (and the organization's own text
        │             when the code matched an organization)
        └── accepted:
              → Creator user created (auth_provider = lti_creator, no usable password)
                and linked to the LMS identity
              ├── first account → LAMB Creator (/assistants), signed in, same window,
              │                   carrying the way back to the activity
              └── already a creator elsewhere ("add an organization")
                                  → back to the activity setup, new organization chosen
```

**Rules:**
- **The launch is the boundary.** A code can be redeemed only with the ticket of a verified instructor launch. Holding the code grants nothing: there is no endpoint that accepts a code on its own, and a student launch never gets a ticket.
- **Locking an organization to its LMS is optional and off by default** (18 November 2026). With no lock and no whitelist, LAMB does not compare the installation a launch names, and launches behave as in 0.8: an upgrade refuses nothing. In Org Admin → Settings → LTI Creator, an organization administrator who opened LAMB Creator from the LMS sees the installation they came from and locks the organization to it with one button; installations already seen launching into the organization can be added the same way, and nothing is typed. The server refuses a change that would lock the administrator out. The lock is a list, so one organization can serve several installations. The installation is the identifier the LMS sends in `tool_consumer_instance_guid`, compared exactly as sent and never parsed: Moodle sends its host name by default (no scheme, port or path), or a site id or free text if its administrator chose so. An LMS that sends none cannot be locked to and keeps working while the organization is unlocked. Code: `backend/lamb/lti_access.py`.
- **The system administrator can restrict LTI 1.1 entry** in Admin → LTI Settings → Allowed LMS installations. The whitelist is optional and off by default; the screen offers the installations already seen and accepts a typed identifier. When it is on, both the whitelist and the organization's lock (if any) must admit the launch, and an empty whitelist refuses every LTI 1.1 launch. The whitelist and the lock govern LTI 1.1 only: an LTI 1.3 platform is admitted by its registration, which already names its organizations. Installations that share an LTI 1.1 secret share trust in the identifier they sign: these checks keep honest installations apart and do not stop an operator who holds the secret. Only a suspended organization is refused on its status.
- **One redemption per launch ticket.** A ticket is claimed atomically before account provisioning. Adding another organization requires a fresh ticket; existing multi-use codes still support multiple instructors.
- **One organization per code.** On LTI 1.1 the code chooses the organization. On LTI 1.3 the code must belong to an organization the platform registration is enabled for. The system organization may have codes too (18 November 2026): it can be the only organization of a small installation. An account obtained with one of its codes is a plain member, never an administrator. The organization LTI Creator tool still does not create accounts there.
- **Codes** are twelve characters in three groups (`XXXX-XXXX-XXXX`; no `0`, `O`, `1` or `I`), multi-use, with an optional expiry time and an optional use limit, and can be disabled and enabled again. The clear value is returned once, when the code is created. LAMB stores an HMAC-SHA256 of it keyed with the JWT secret (`LAMB_JWT_SECRET`, else `WEBUI_SECRET_KEY`) and its last four characters: **if that secret changes, existing codes stop matching** and new ones must be created.
- **Attempts are limited:** five refused attempts in fifteen minutes for one LMS identity block further attempts for that window. Attempts are logged with their outcome and never with the code.
- **Never two LTI creator accounts in one organization** for the same LMS user; a code of an organization the person already belongs to is refused with a message. An account with a password and the same email address is another matter and does not stand in the way.
- **Another LMS, another person.** On LTI 1.1 an account obtained with a code belongs to the LMS instance it was obtained from. The same user id arriving from another instance is not identified as that account, and a code of the organization does not hand the account over (the launch is told that an account for that LMS user exists from another LMS).
- **The account** is the same kind of account the LTI Creator tool creates (`lti_creator_{org_slug}_{lti_user_id}@lamb-lti.local`). It is entered only through the LMS.
- **Page text:** each organization can write the text an instructor without an account reads (who hands out the codes). The system organization's text is the deployment default. The page shows an organization's own text when the launch points at exactly one organization (an LTI 1.3 registration enabled for a single organization) and under the message when one of its codes is refused; on LTI 1.1 the organization is unknown until the code is entered, so the default is shown.

**Between the activity and LAMB Creator (activity session):**
- Every token issued from a launch carries the time of the launch (`lti_launched_at`). For **four hours** from it the instructor can open LAMB Creator from the setup page or the dashboard (`POST /lamb/v1/lti/creator-session`), come back (`GET /lamb/v1/lti/return`), add an organization and switch organization. Afterwards the activity is opened from the LMS again. The setup page's own token lasts two hours (`LTI_SETUP_JWT_EXPIRY`).
- LAMB stays in the window the LMS opened. LAMB Creator keeps the return token per browser tab (`sessionStorage`), not in the address, and shows a bar that leads back to the activity.
- The Creator session issued from a launch carries the LMS identity (`lti_identity` claim). `GET /creator/me` returns the current `organization` and `lti_organizations` (the person's other LTI creator accounts); `POST /creator/lti/switch-organization` issues a session for another of them.
- Offered for entry and switching: every account the launch identifies (see "Who an instructor is", §8.2.1), whatever email the launch carries: the same LMS user enters any of their organizations. An account obtained with a creator code is offered to launches from the LMS instance it was obtained from; an account created by the LTI Creator tool, which keeps no record of an instance, is recognised by the LMS user alone, as that tool recognises it. Where an administrator enabled the whitelist or locked an organization, an account of an organization the installation may not enter is not offered. Accounts that sign in with a password are not entered from a launch.

**Key Endpoints:**

| Endpoint | Who | What |
|----------|-----|------|
| `POST /lamb/v1/lti/onboarding` | Instructor (form: `ticket`, `code`) | Redeem a code |
| `GET /lamb/v1/lti/onboarding?token=<setup token>` | Instructor who is already a creator | The same page, as "add an organization" |
| `POST /lamb/v1/lti/creator-session` | Instructor (JSON: `token`, `creator_user_id`) | `{url}` of LAMB Creator for one of the person's LTI creator accounts |
| `GET /lamb/v1/lti/return?token=<return token>` | Instructor | Back to the activity: dashboard when configured, setup otherwise |
| `GET /creator/admin/org-admin/settings/creator-codes` | Org admin | Codes (label, last four characters, status, uses, expiry) and the page text |
| `POST /creator/admin/org-admin/settings/creator-codes` | Org admin (`label`, `expires_at`, `max_uses`) | Create a code; the only response that contains it |
| `PUT /creator/admin/org-admin/settings/creator-codes/{code_id}` | Org admin (`enabled`) | Disable or enable a code |
| `PUT /creator/admin/org-admin/settings/creator-codes/page-text` | Org admin (`page_text`) | Set the text; empty restores the default |
| `POST /creator/lti/switch-organization` | LTI creator (`creator_user_id`) | `{url}` with a session in another organization |

A system admin can pass `?org=<slug>` to the four org-admin endpoints.

**Database Tables (migration 36):**
- `lti_creator_codes` — one row per code: organization, `code_hash`, `hint` (last four characters), label, `enabled`, `expires_at`, `max_uses`, `use_count`
- `lti_creator_code_redemptions` — which code created which Creator user, for which LMS identity (hashed) and LMS instance, protocol and launch; the email column is a record of what the LMS sent and decides nothing
- `lti_onboarding_attempts` — outcome and time of each attempt per LMS identity (hashed); the source of the attempt limit
- `organizations.config.lti_onboarding.page_text` — the organization's text

**Not in 0.9:** the creator-code page is English only; LTI 1.3 redemption and the change of a tool between LTI 1.1 and LTI 1.3 were exercised against a local Moodle 4.5 (28 November 2026), not against an institutional LMS.

### 8.3 Assistant Sharing

**Two-Level Permission System:**

| Org `sharing_enabled` | User `can_share` | Result |
|----------------------|------------------|--------|
| ✅ | ✅ | Can share |
| ✅ | ❌ | Cannot share |
| ❌ | ✅ | Cannot share |
| ❌ | ❌ | Cannot share |

**Access Levels:**

| Action | Owner | Shared User |
|--------|-------|-------------|
| View/Chat | ✅ | ✅ |
| Edit/Delete | ✅ | ❌ |
| Publish | ✅ | ❌ |
| Manage sharing | ✅ | ❌ |

**Key Endpoints:**
- `GET /lamb/v1/assistant-sharing/check-permission`
- `GET /lamb/v1/assistant-sharing/shares/{id}`
- `PUT /lamb/v1/assistant-sharing/shares/{id}`

### 8.4 Chat Analytics

**Purpose:** Provide assistant owners insights into usage.

**Features:**
- Chat list with filtering and pagination
- Full conversation detail view
- Usage statistics (total chats, unique users, messages)
- Activity timeline (configurable period)
- Privacy-respecting anonymization (default on)

**Key Endpoints:**
- `GET /creator/analytics/assistant/{id}/chats`
- `GET /creator/analytics/assistant/{id}/chats/{chat_id}`
- `GET /creator/analytics/assistant/{id}/stats`
- `GET /creator/analytics/assistant/{id}/timeline`

> Implementation details are documented in `chat_analytics_project.md` in the private enterprise repository.

### 8.5 User Blocking

**Purpose:** Disable accounts without deleting data.

**Behavior:**
- Set `Creator_users.enabled = false`
- Blocked users get 403 on login
- Published assistants remain accessible
- Shared resources remain functional

**Key Endpoints:**
- `PUT /creator/admin/users/{id}/disable`
- `PUT /creator/admin/users/{id}/enable`
- `POST /creator/admin/users/disable-bulk`

### 8.6 Admin User Management

**User Type Display in Admin UI:**

The admin user management panel identifies users by type with color-coded badges:

| User Type | Badge | Criteria |
|-----------|-------|----------|
| Admin | Red | Creator_users.role = 'admin' |
| Org Admin | Purple | organization_role IN ('admin', 'owner') |
| LTI Creator | Blue | auth_provider = 'lti_creator' |
| Creator | Green | Default for creator users |
| End User | Gray | user_type = 'end_user' |

**LTI Creator User Management:**
- Displayed with blue "LTI Creator" badge
- Filter dropdown includes "LTI Creator" option
- Password change button disabled (LTI users have dummy passwords)
- Can be enabled/disabled by admin
- Can be promoted to organization admin by a system admin

### 8.7 Agent-Assisted Creator (AAC)

**Purpose:** Conversational agent that helps educators design, configure, test, and refine AI learning assistants. Internal codename: Pastor.

**Architecture:** The AAC runs as a backend module (`backend/lamb/aac/`) inside the existing FastAPI process. It uses `OrganizationConfigResolver` for LLM configuration — API keys stay in-process, never exposed to clients.

**Key Components:**

| Component | Location | Purpose |
|-----------|----------|---------|
| Liteshell | `lamb/aac/liteshell/` | CLI-shaped tool interface. Parses command strings (e.g., `lamb assistant get 4`) and calls Creator Interface HTTP endpoints via `LambClient` (from `lamb-cli`). Same code path as the frontend and CLI — validation, sanitization, and auth all enforced. Local-only commands (`docs.index`, `docs.read`, `help`) read files directly. |
| Agent Docs | `lamb/aac/docs/` | Agent-readable LAMB documentation. 10 topic files with YAML front matter (semantic tags for question routing). Accessed via `docs.index` and `docs.read` liteshell commands. |
| Agent Loop | `lamb/aac/agent/loop.py` | Async LLM tool-calling loop with authorization. |
| Completed tool results | [Turn projection v1](../../backend/lamb/aac/turn_projection.py) | Freeze the model view once per user turn. Preserve the audit, stored messages, call IDs, approval payloads and active workflow. |
| Authorization | `lamb/aac/authorization.py` | JSON policy (auto/ask/never) per action. Write commands require user confirmation via Python-level classifier, not LLM prompting. |
| Session Manager | `lamb/aac/session_manager.py` | Session CRUD. Table: `aac_sessions` (Migration 14). |
| Session Logger | `lamb/aac/session_logger.py` | JSONL file logging per session for research. Config: `AAC_SESSION_LOGGING`, `AAC_LOG_PATH`. |
| Skills | `lamb/aac/skills/*.md` | Declarative skill files loaded into the agent's system prompt. |
| Router | `lamb/aac/router.py` | FastAPI endpoints at `/creator/aac/`. |

**Model history.** Before the first provider call of a turn, the agent selects paired tool results followed by an answer. Version 1 replaces eligible previews and result pages of at least 2 KiB with a receipt of at most 1 KiB. Smaller views, complete results within the original shell allowance, workflow instructions and approval controls remain in place. Interrupted replies cannot authorize compaction. A prior unbounded result without a verifiable reference gets a limitation notice. The agent never recreates an expired snapshot from a transcript. The paired call still contains the original command. A historical read checks current permission every time.

Run `python -m lamb.aac.context_report PATH` from `backend` on a private log directory. `completed_result_projection` measures the byte savings in changed result content once per projected turn. `message_prefix_changes` separates a change at the first observed request of a turn from one during that turn. Equality of messages alone cannot establish that the provider reused its cache. The [regression suite](../../backend/tests/test_aac_turn_projection.py) reopens a SQLite session and compares the entire serialized request with and without the replacements.

**Key Endpoints:**

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/creator/aac/sessions` | Start a design session |
| GET | `/creator/aac/sessions` | List sessions |
| GET | `/creator/aac/sessions/{id}` | Get session + conversation |
| DELETE | `/creator/aac/sessions/{id}` | Archive session |
| POST | `/creator/aac/sessions/{id}/message` | Send message, get agent response |

**CLI:** `lamb aac start|sessions|get|delete|message|chat|history`

> Full design details (`projects/lamb-agent-assisted-creator.md`, `projects/aac-backlog.md`) live in the private enterprise repository.

### 8.8 Assistant Test Scenarios & Evaluation

**Purpose:** Structured testing and evaluation framework for assistants. Educators define test prompts, run them through the real completion pipeline, and record evaluations. Foundation for the evaluation framework described in issue #172.

**Data Model:**

| Table | Purpose |
|-------|---------|
| `assistant_test_scenarios` | Test scenarios: title, messages, expected behavior, type (single_turn/multi_turn/adversarial) |
| `assistant_test_runs` | Execution results: input, output, token usage, model, assistant config snapshot |
| `assistant_test_evaluations` | Evaluations: verdict (good/bad/mixed), notes, evaluator (user/agent) |

Tables created via Migration 15.

**Test Runner:** Executes scenarios through the **real completion pipeline** — same code path as production (RAG retrieval, prompt processing, connector). Tracks token usage and elapsed time per run.

**Debug Bypass:** Adding `debug_bypass: true` to a completion request (via the creator interface) overrides the connector to `bypass`, showing the fully constructed messages the LLM would receive — system prompt, RAG context, processed prompt — without calling the LLM. Zero tokens consumed. Available via:
- `lamb chat <id> --bypass -m "question"` (CLI)
- `lamb test run <id> --bypass` (test framework)
- `lamb assistant debug <id> --message "question"` (AAC liteshell)

**Key Endpoints:**

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/creator/assistant/{id}/tests/scenarios` | Create scenario |
| GET | `/creator/assistant/{id}/tests/scenarios` | List scenarios |
| POST | `/creator/assistant/{id}/tests/run` | Run scenarios (supports `debug_bypass`) |
| GET | `/creator/assistant/{id}/tests/runs` | List runs with results |
| GET | `/creator/assistant/{id}/tests/runs/{rid}` | Full run detail |
| POST | `/creator/assistant/{id}/tests/runs/{rid}/evaluate` | Submit evaluation |
| GET | `/creator/assistant/{id}/tests/evaluations` | List evaluations |

**CLI:** `lamb test scenarios|add|run|runs|run-detail|evaluate|evaluations`

---

### 8.9 EvaluAItor (rubric-based assessment)

An assistant holds a reference to a rubric. A completion reads the current saved
version. To grade against a stable copy while editing a new version, duplicate
the rubric and keep the original attached to the assessment.

#### Storage and access

The [schema](../../backend/lamb/migrations.py) creates the prefixed `rubrics`
table. The integer `id` is internal. Use the row's unique `rubric_id` in URLs and
assistant metadata, even if a document contains an older `rubricId`. The row
also records `organization_id`, `owner_email`, title, description, creation and
update times, visibility (`is_public`), gallery status (`is_showcase`), an optional
`parent_rubric_id` and the `rubric_data` JSON document.

The [document validator](../../backend/lamb/evaluaitor/rubric_validator.py)
expects a title, description, metadata with `createdAt` and `modifiedAt`, a
positive `maxScore` and a `scoringType` of `points`, `percentage`, `holistic`,
`single-point` or `checklist`. Each criterion has an ID, name, description,
nonnegative weight and at least two levels. A level has an ID, label,
description and numeric score.

The [evaluation formatter](../../backend/lamb/evaluaitor/rubric_service.py)
asks the model to weight each level score by `weight / 100`, sum the results and
scale by `maxScore` divided by the highest level score of the first criterion.
Use weights totalling 100 and a common positive maximum across criteria.
Structural validation alone does not ensure these assumptions hold.

[Lookup](../../backend/lamb/evaluaitor/rubric_database.py) allows the owner or
a member of the same organization for a public rubric. The public gallery can
also list system templates. Use the accessible picker for attachment. A listing
in the gallery alone does not grant read or write access to an arbitrary ID.
Duplicating a readable rubric creates an independent private copy.

#### Creator API

All [routes](../../backend/creator_interface/evaluaitor_router.py) below are
relative to `/creator/rubrics`. Substitute the row's `rubric_id` for `{id}`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | base | List owned rubrics. |
| GET | `/public` | Browse public organization and system templates. |
| GET | `/accessible` | Search the owner's and accessible organization rubrics for the assistant picker. |
| POST | base | Create from form fields, with `criteria` encoded as JSON. |
| GET | `/{id}` | Read a permitted rubric. |
| PUT | `/{id}` | Save edits to an owned rubric with the form used for creation. |
| DELETE | `/{id}` | Delete an owned rubric. |
| PUT | `/{id}/visibility` | Set `is_public` for organization sharing. |
| PUT | `/{id}/showcase` | Set `is_showcase` as an administrator. Enabling it makes the rubric public. |
| POST | `/{id}/duplicate` | Create a private copy. |
| POST | `/import` | Upload a UTF-8 `.json` file as multipart field `file`. |
| GET | `/{id}/export/json` | Download the editable document for reimport. |
| GET | `/{id}/export/markdown` | Download a human-readable rendering. Markdown is export-only. |
| POST | `/ai-generate` | Propose a new rubric from a JSON request. |
| POST | `/{id}/ai-modify` | Propose a revision from form field `prompt` (10 to 1,000 characters). |

[AI generation](../../backend/lamb/evaluaitor/ai_generator.py) accepts a natural
language `prompt`, an optional `language` (default `en`) and an optional `model`.
It uses the requester's organization configuration and a localized prompt,
extracts JSON from the model reply and checks the rubric structure. Check
`success` before using the proposed `rubric`.

The [revision preview](../../backend/lamb/evaluaitor/rubric_revision.py) sends
the saved rubric content and requested change to the configured model. It
keeps the original metadata and row identifier, checks the draft and reports
the changed fields. Review the proposal before issuing the ordinary create or
update request. Neither AI route saves a proposal automatically.

#### Completion pipeline

Select `rubric_rag` as `rag_processor` and `simple_augment` as
`prompt_processor`. The [rubric processor](../../backend/lamb/completions/rag/rubric_rag.py)
reads `rubric_id` and `rubric_format` from assistant metadata, with a fallback
to `api_callback`. It checks access using the assistant owner's email. If the
ID, owner or permitted row is missing, the processor returns no rubric content.
A successful lookup renders the evaluation instructions as Markdown by
default, or as JSON for `rubric_format: "json"`. The result includes a source
entry with the rubric identifier, title, description and format.

The [prompt processor](../../backend/lamb/completions/pps/simple_augment.py)
supports two layouts.

- **System instructions.** Omit `{context}` from the prompt template. The
  processor appends `system_context` to the assistant's system prompt and
  passes the student's message through without applying the template. The
  rubric instructions request a final line of `FINAL SCORE: N` in English.
  For example, 17 out of 20 becomes `FINAL SCORE: 8.5`. Supervised Assessment
  reads this line on the 0 to 10 scale. The teacher reviews the result.
- **Template placement.** A literal `{context}` selects the older layout.
  For example, `Use this rubric: {context} Assess this work: {user_input}`
  places the rubric and submission together in the user message. This path
  does not add the system layout's final score instruction.

Regression tests cover [both layouts](../../backend/tests/test_rubric_in_system_prompt.py),
[selection and visibility](../../backend/tests/test_rubric_pages.py),
[export](../../backend/tests/test_rubric_export.py) and
[revision previews](../../backend/tests/test_rubric_revision.py).

---

## 9. Frontend Architecture

> For 0.9 see [the three application builds and shared package](activity_modules.md#5-build-only-the-frontend-you-need).

The project uses Svelte 5 , with Javascript and JSDOC ( NOT Typescript !!! repeat NOT Typescript!!! )
### 9.1 Structure

```
/frontend/svelte-app/
├── src/
│   ├── routes/                  # SvelteKit pages
│   │   ├── +layout.svelte       # Root layout
│   │   ├── +page.svelte         # Home
│   │   ├── assistants/          # Assistant management
│   │   ├── knowledge-bases/     # KB management
│   │   ├── admin/               # System admin
│   │   └── org-admin/           # Org admin
│   │
│   └── lib/
│       ├── components/          # UI components
│       ├── services/            # API clients
│       ├── stores/              # Svelte stores
│       └── config.js            # Runtime config
```

### 9.2 Key Routes

| Route | Purpose |
|-------|---------|
| `/` | Home (redirects to /assistants) |
| `/assistants` | Assistant list and management |
| `/knowledge-bases` | KB list and management |
| `/admin` | System admin panel |
| `/org-admin` | Organization admin |

### 9.3 UX Patterns (Critical)

#### Form Dirty State Tracking

**Problem:** Svelte 5's reactivity can overwrite user edits on prop reference changes.

**Solution:**
```javascript
let formDirty = $state(false);
let previousId = $state(null);

// Mark dirty on user input
function handleFieldChange() {
    formDirty = true;
}

// Only repopulate on meaningful changes
$effect(() => {
    if (data?.id !== previousId) {
        if (!formDirty) {
            populateFormFields(data);
            previousId = data.id;
        }
    }
});

// Reset on save
async function handleSave() {
    await saveData();
    formDirty = false;
}
```

#### Async Data Loading Race Conditions

**⚠️ CRITICAL:** Setting selections before options load causes silent failures.

**Problem:**
```javascript
// ❌ BAD - Race condition
selectedKnowledgeBases = ["abc123"];  // Set selection
fetchKnowledgeBases();                 // Load async - happens LATER
// bind:group can't match to empty list!
```

**Solution:**
```javascript
// ✅ CORRECT - Load then select
async function populateFormFields(data) {
    await fetchKnowledgeBases();  // Wait for options
    selectedKnowledgeBases = data.RAG_collections?.split(',') || [];
}
```

#### Preventing Spurious Repopulation

**Problem:** Reference changes (not data changes) trigger form reset.

**Solution:** Use ID-based change detection:
```javascript
$effect(() => {
    const idChanged = data?.id !== previousId;
    if (idChanged) {
        populateFormFields(data);
        previousId = data.id;
    }
    // Skip reference-only changes
});
```

### 9.4 Service Layer Pattern

```javascript
// lib/services/assistantService.js
import { getApiUrl } from '$lib/config';

export async function getAssistants(token) {
    const response = await fetch(getApiUrl('/creator/assistant/list'), {
        headers: { 'Authorization': `Bearer ${token}` }
    });
    return response.json();
}
```

### 9.5 Runtime Configuration

```javascript
// static/config.js
window.LAMB_CONFIG = {
    api: {
        lambServer: 'http://localhost:9099',
        owebuiServer: 'http://localhost:8080'
    }
};
```

---

### 9.6 Frontend Resilience Patterns (Required)

These patterns are mandatory for any new frontend code. They exist because we keep finding the same class of "frontend goes unresponsive, reload fixes it" bugs (issue #352 catalogues 38 instances). Each pattern below has a corresponding ESLint-style smell to scan for in code review.

Run `npm run check:resilience` in `frontend/svelte-app` before submitting a change. The native chat workflow runs this check on pull requests. The same Svelte syntax tree powers the `lamb/resilience` ESLint rule and the check, which also handles scripts in TypeScript. It flags a direct loading assignment or store update to true when the following await has no matching reset in `finally`. It also flags writes to component state after an await in inline `onMount` and `$effect` callbacks, including immediately invoked functions. Use a guard such as `if (!isMounted) return` after the await and invalidate it on teardown. During review, follow calls into helpers, verify that cleanup runs, and check overlapping requests. The rule cannot prove these properties across functions.

#### 9.6.1 Loading flags must use `try/finally`

**Rule:** any `loading = true` (or `set(true)`) MUST have a matching reset in a `finally` block, never only in the success branch and never only in `catch`.

```javascript
// ❌ BAD — error path leaks loading=true forever
async function submit() {
  loading = true;
  const result = await api.call();
  if (result.success) { handleOk(); loading = false; }
  else { error = result.error; }   // loading still true
}

// ❌ BAD — uncaught throw leaks loading=true forever
async function submit() {
  loading = true;
  const result = await api.call();   // throws? we never reach next line
  loading = false;
}

// ✅ GOOD — every exit path resets loading
async function submit() {
  loading = true;
  error = null;
  try {
    const result = await api.call();
    if (result.success) handleOk();
    else error = result.error;
  } catch (e) {
    error = e instanceof Error ? e.message : String(e);
  } finally {
    loading = false;
  }
}
```

**Symptom this prevents:** spinners stuck spinning, submit buttons permanently disabled after a network blip.

#### 9.6.2 `await` in `onMount` / `$effect` requires a mounted-check

**Rule:** any async work started in `onMount` or `$effect` MUST check it's still mounted before writing reactive state. Use a local `cancelled` flag plus a teardown.

```javascript
// ❌ BAD — setState on destroyed component if user navigates away mid-fetch
onMount(async () => {
  const data = await api.get(id);
  state = data;
});

// ✅ GOOD
onMount(() => {
  let cancelled = false;
  (async () => {
    try {
      const data = await api.get(id);
      if (!cancelled) state = data;
    } catch (e) {
      if (!cancelled) error = e.message;
    }
  })();
  return () => { cancelled = true; };
});
```

**Symptom this prevents:** stale data from a previous resource appearing after rapid navigation; console errors about updates on destroyed components.

#### 9.6.3 Cancellable fetches use `AbortController`

**Rule:** any fetch that depends on a prop/route param that can change MUST be abortable, and the previous fetch MUST be aborted when the dependency changes.

```javascript
// ✅ GOOD
let abortController = null;

async function loadResource(id) {
  if (abortController) abortController.abort();
  abortController = new AbortController();

  loading = true;
  try {
    const data = await fetch(`/api/${id}`, { signal: abortController.signal })
      .then(r => r.json());
    state = data;
  } catch (e) {
    if (e.name === 'AbortError') return;   // expected on rapid switch
    error = e.message;
  } finally {
    loading = false;
  }
}

onDestroy(() => abortController?.abort());
```

**Symptom this prevents:** clicking through items in a list shows the wrong details because an earlier request resolved last.

#### 9.6.4 401 must be handled centrally, not per call site

**Rule:** all API calls go through a shared `apiFetch` wrapper that:
1. Attaches the bearer token
2. On 401, calls `clearCurrentSession()` from `$lib/session/sessionManager.js` and redirects to login
3. On 403, surfaces a permission error with a redirect option

Do NOT reimplement 401 handling in each service file. Do NOT silently return `{success:false}` on 401 — that lets the user keep clicking buttons that will all fail.

```javascript
// $lib/services/apiClient.js — single source of truth
import { goto } from '$app/navigation';
import { clearCurrentSession } from '$lib/session/sessionManager';

export async function apiFetch(path, options = {}) {
  const token = getAuthToken();
  const res = await fetch(getApiUrl(path), {
    ...options,
    headers: {
      ...(options.headers || {}),
      'Authorization': token ? `Bearer ${token}` : ''
    }
  });

  if (res.status === 401) {
    clearCurrentSession();
    await goto('/login');
    throw new Error('Session expired');
  }
  return res;
}
```

**Symptom this prevents:** "everything is broken until I reload" — the classic OWI session-expiry symptom.

#### 9.6.5 Timers and streams must be cleaned up on destroy

**Rule:** every `setInterval`, `setTimeout`, `EventSource`, and `fetch().body.getReader()` started in a component MUST have a matching cleanup in `onDestroy` (or returned from `onMount`).

```javascript
// ❌ BAD — timer fires after unmount
function showSuccess() {
  successMessage = 'Saved';
  setTimeout(() => { successMessage = ''; }, 4000);
}

// ✅ GOOD
let successTimer = null;
function showSuccess() {
  successMessage = 'Saved';
  clearTimeout(successTimer);
  successTimer = setTimeout(() => { successMessage = ''; }, 4000);
}
onDestroy(() => clearTimeout(successTimer));
```

For streaming readers, use `AbortController.signal` on the fetch and call `.abort()` from `onDestroy`. The `getReader()` loop will reject with `AbortError` on the next read, breaking cleanly.

**Symptom this prevents:** memory leaks; ghost background HTTP traffic after navigation; stale toasts appearing on the wrong page.

#### 9.6.6 Top-level `await` in `+layout.js` / `+layout.svelte` needs a fallback

**Rule:** anything awaited in `load()` that can fail (locale JSON, runtime config fetch) MUST have a `.catch()` that allows the layout to render with a sensible fallback. A rejected `load()` blanks the page.

```javascript
// ❌ BAD — locale 404 blanks the entire app
export const load = async () => {
  setupI18n();
  await waitLocale();
  return {};
};

// ✅ GOOD
export const load = async () => {
  setupI18n();
  try {
    await waitLocale();
  } catch (e) {
    console.error('Locale load failed, using fallback', e);
    // fallback locale is already set by setupI18n()
  }
  return {};
};
```

#### 9.6.7 Stores holding user-scoped state must register with `sessionManager`

**Rule:** any store that caches per-user data (assistants, KBs, AAC sessions, drafts, tabs) MUST expose a `reset()` method and be invoked from `resetAllUserScopedStores()` in `$lib/session/sessionManager.js`. Never hold user state in module-level variables that survive logout.

```javascript
// $lib/stores/myThing.js
function createMyThingStore() {
  const { subscribe, set, update } = writable(initialState);
  return {
    subscribe,
    // …other methods
    reset: () => set(initialState)   // ← required
  };
}

// $lib/session/sessionManager.js — register here
import { myThing } from '$lib/stores/myThing';
export function resetAllUserScopedStores() {
  // …
  myThing.reset();
}
```

**Symptom this prevents:** previous user's data appearing after re-login on the same browser.

#### 9.6.8 No silent error swallowing on data fetches

**Rule:** `Promise.all([call1.catch(()=>[]), call2.catch(()=>[])])` is forbidden for primary data loads. It conflates "empty result" with "request failed", so the UI shows "no items" when in reality the user should see an error and a retry option.

If you genuinely want a partial-failure-tolerant fetch, surface the partial state explicitly (`{ owned: [...], shared: null, sharedError: '...' }`) so the UI can show a banner.

#### 9.6.9 Polling loops check errors and unmount

**Rule:** `setInterval` polls MUST:
1. Stop on unmount (cleared from `onDestroy`)
2. Stop on auth errors (don't keep hammering after 401)
3. Surface non-transient errors after N retries (don't silently spin forever)

```javascript
// ✅ GOOD pattern
let pollTimer = null;
let pollFailures = 0;

async function pollOnce() {
  try {
    const status = await apiFetch(`/items/${id}/status`).then(r => r.json());
    state = status;
    pollFailures = 0;
  } catch (e) {
    pollFailures += 1;
    if (pollFailures >= 5) {
      pollError = 'Lost connection to server';
      stopPolling();
    }
  }
}

function startPolling() {
  pollOnce();
  pollTimer = setInterval(pollOnce, 3000);
}
function stopPolling() {
  clearInterval(pollTimer);
  pollTimer = null;
}
onDestroy(stopPolling);
```

#### 9.6.10 Code-review checklist (paste into PR template)

For any frontend PR:

- [ ] Every `loading = true` has a `finally { loading = false }` (Pattern A)
- [ ] Every `await` in `onMount`/`$effect` has a mounted-check (Pattern B)
- [ ] Cancellable fetches use `AbortController` and abort on dep change (Pattern C)
- [ ] All API calls go through `apiFetch` (no direct `fetch()` to backend) (Pattern D)
- [ ] Every `setInterval`/`setTimeout`/stream has cleanup in `onDestroy` (Pattern E)
- [ ] No `Promise.all([call.catch(()=>[])])` for primary loads
- [ ] User-scoped stores have `reset()` and are wired into `sessionManager`
- [ ] Top-level `await` in layout has a `.catch()` fallback

---

## 10. Development & Deployment

### 10.1 Quick Start

```bash
# Clone
git clone https://github.com/Lamb-Project/lamb.git
cd lamb

# Setup
./scripts/setup.sh

# Start all services
docker-compose up -d

# Access
# - Frontend: http://localhost:5173
# - Backend: http://localhost:9099
# - Open WebUI: http://localhost:8080
# - KB Server: http://localhost:9090
```

### 10.2 Development Workflow

**Backend:**
```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --reload --port 9099
```

**Frontend:**
```bash
cd frontend/svelte-app
npm install
npm run dev
```

### 10.3 Key Environment Variables

| Variable | Purpose | Default |
|----------|---------|---------|
| `LAMB_DB_PATH` | LAMB database directory | `.` |
| `OWI_DATA_PATH` | OWI data directory | - |
| `LAMB_BEARER_TOKEN` | API key for completions | `0p3n-w3bu!` |
| `LAMB_JWT_SECRET` | Secret key for signing LAMB JWT tokens | (required) |
| `LAMB_JWT_EXPIRATION_HOURS` | JWT token expiration time in hours | `24` |
| `OPENAI_API_KEY` | OpenAI API key | - |
| `KB_SERVER_URL` | KB server address | `http://localhost:9090` |
| `OWI_BASE_URL` | OWI internal URL | `http://openwebui:8080` |
| `OWI_PUBLIC_BASE_URL` | OWI public URL | - |
| `LTI_GLOBAL_CONSUMER_KEY` | Unified LTI consumer key | `lamb` |
| `LTI_GLOBAL_SECRET` | Unified LTI shared secret | (falls back to `LTI_SECRET`) |
| `LTI_SECRET` | Legacy student LTI secret | - |
| `LLM_REQUEST_TIMEOUT` | OpenAI request timeout (seconds) | `120` |
| `LLM_CONNECT_TIMEOUT` | TCP connect timeout (seconds) | `10` |
| `LLM_MAX_CONNECTIONS` | Max connections per client pool | `50` |
| `OLLAMA_REQUEST_TIMEOUT` | Ollama request timeout (seconds) | `120` |

> See [.env.next.example](../.env.next.example) for the complete list of environment variables.

### 10.4 Database Migrations

LAMB uses automatic migrations on startup. To add a new field:

1. Add migration code in `lamb/database_manager.py` → `run_migrations()`:
```python
def run_migrations(self):
    cursor.execute("PRAGMA table_info(Creator_users)")
    columns = [row[1] for row in cursor.fetchall()]
    
    if 'my_new_field' not in columns:
        cursor.execute("""
            ALTER TABLE Creator_users 
            ADD COLUMN my_new_field TEXT DEFAULT ''
        """)
```

2. Migrations run automatically on backend startup
3. Designed for backward compatibility (always use DEFAULT values)

### 10.5 Testing

**Test Locations:**
- `/testing/playwright/` — E2E tests with Playwright
- `/testing/unit-tests/` — Python unit tests
- `/testing/curls/` — API test scripts
- `/testing/load_test_completions.py` — Concurrent load test for completions endpoint

**Running Playwright Tests:**
```bash
cd testing/playwright
npm install
npx playwright test
```

**Running Load Tests:**
```bash
# Test with 30 concurrent users
python3 testing/load_test_completions.py --users 30 --url http://localhost:9099

# Test with 50 concurrent users and custom timeout
python3 testing/load_test_completions.py --users 50 --url http://localhost:9099 --timeout 180
```

### 10.6 Production Checklist

- [ ] Change `LAMB_BEARER_TOKEN` from default
- [ ] Set `LAMB_JWT_SECRET` to a secure random value
- [ ] Configure SSL/TLS via Caddy or reverse proxy
- [ ] Set up database backups
- [ ] Configure organization LLM API keys
- [ ] Review logging levels (`GLOBAL_LOG_LEVEL=WARNING`)
- [ ] Set up monitoring
- [ ] Verify password migration from OWI completed (automatic on first startup)

---

## 11. Logging System

### 11.1 Centralized Configuration

All logging uses the centralized module at `lamb/logging_config.py`:

```python
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="API")
logger.info("Processing request")
```

### 11.2 Environment Variables

**Global:**
```bash
GLOBAL_LOG_LEVEL=WARNING  # Default for all components
```

**Component-Specific (optional overrides):**
```bash
MAIN_LOG_LEVEL=INFO
API_LOG_LEVEL=WARNING
DB_LOG_LEVEL=DEBUG
RAG_LOG_LEVEL=INFO
EVALUATOR_LOG_LEVEL=WARNING
OWI_LOG_LEVEL=WARNING
```

### 11.3 Log Levels

| Level | Use For |
|-------|---------|
| `DEBUG` | Detailed debugging info |
| `INFO` | General operational events |
| `WARNING` | Unexpected but handled situations |
| `ERROR` | Errors requiring attention |
| `CRITICAL` | System failures |

### 11.4 Configuration Examples

**Development:**
```bash
GLOBAL_LOG_LEVEL=DEBUG
```

**Production:**
```bash
GLOBAL_LOG_LEVEL=WARNING
```

**Debugging specific component:**
```bash
GLOBAL_LOG_LEVEL=WARNING
DB_LOG_LEVEL=DEBUG
```

---

## 12. Quick Reference

### 12.1 "I Want To..." Directory

| Task | Where to Look |
|------|---------------|
| Add API endpoint | `creator_interface/` or `lamb/` routers |
| Create plugin | `lamb/completions/{pps,connectors,rag}/` |
| Add database field | `lamb/database_manager.py` → `run_migrations()` |
| Add frontend page | `frontend/svelte-app/src/routes/` |
| Configure logging | `lamb/logging_config.py` + env vars |
| Understand completion flow | `lamb/completions/main.py` |
| Debug what the LLM sees | `lamb chat <id> --bypass` or `debug_bypass` flag |
| Debug OWI chat integration | `lamb/owi_bridge/` |
| Work on AAC agent | `lamb/aac/` (liteshell, agent loop, skills, router) |
| Add test scenarios | `lamb/services/test_service.py`, `test_router.py` |

### 12.2 Key Files by Task

| Task | Primary Files |
|------|---------------|
| **Auth & AuthContext** | `lamb/auth_context.py`, `lamb/auth.py`, `creator_interface/main.py` |
| **OWI Chat Handoff** | `lamb/owi_bridge/owi_users.py` |
| **Assistants** | `creator_interface/assistant_router.py`, `lamb/assistant_router.py` |
| **Completions** | `lamb/completions/main.py`, `lamb/completions/connectors/` |
| **KBs** | `creator_interface/knowledges_router.py`, `kb_server_manager.py` |
| **Orgs** | `creator_interface/organization_router.py`, `lamb/organization_router.py` |
| **LTI (Unified)** | `lamb/lti_router.py`, `lamb/lti_activity_manager.py` |
| **LTI (Student legacy)** | `lamb/lti_users_router.py` |
| **LTI (Creator)** | `lamb/lti_creator_router.py` |
| **AAC (Agent-Assisted Creator)** | `lamb/aac/router.py`, `lamb/aac/agent/loop.py`, `lamb/aac/liteshell/` |
| **Test Scenarios & Evaluation** | `lamb/services/test_service.py`, `lamb/services/test_router.py` |
| **Frontend** | `frontend/svelte-app/src/routes/`, `src/lib/components/` |

### 12.3 Common Patterns

**Adding a Protected Endpoint (with AuthContext):**
```python
from lamb.auth_context import AuthContext, get_auth_context

@router.get("/my-endpoint")
async def my_endpoint(auth: AuthContext = Depends(get_auth_context)):
    # auth.user is always populated (401 raised automatically if token invalid)
    user_email = auth.user['email']
    org = auth.organization
    # Your logic here
    return {"success": True}
```

**Admin-Only Endpoint:**
```python
@router.get("/admin/my-endpoint")
async def admin_endpoint(auth: AuthContext = Depends(get_auth_context)):
    auth.require_system_admin()  # Raises 403 if not system admin
    # Admin logic here
```

**Org-Admin Endpoint (scoped to their organization):**
```python
@router.put("/org/{org_id}/settings")
async def update_org_settings(org_id: int, auth: AuthContext = Depends(get_auth_context)):
    auth.require_org_admin()  # Raises 403 if not org admin or system admin
    # IMPORTANT: also verify the target org matches the user's org
    if not auth.is_system_admin and auth.organization.get("id") != org_id:
        raise HTTPException(status_code=403, detail="Access denied for this organization")
    # Update settings...
```

**Resource Access Guarded Endpoint:**
```python
@router.delete("/assistant/{assistant_id}")
async def delete_assistant(assistant_id: int, auth: AuthContext = Depends(get_auth_context)):
    # Raises 404 if assistant doesn't exist, 403 if user isn't owner or org admin
    auth.require_assistant_access(assistant_id, level="owner_or_admin")
    # Proceed with deletion...
```

**Optional Auth (for public-ish endpoints):**
```python
from lamb.auth_context import get_optional_auth_context

@router.get("/public-or-private")
async def flexible_endpoint(auth: Optional[AuthContext] = Depends(get_optional_auth_context)):
    if auth:
        # Authenticated — scope to user's org
        return get_data_for_org(auth.organization['id'])
    else:
        # Anonymous — return public data only
        return get_public_data()
```

**Checking Feature Flags:**
```python
@router.post("/share-assistant")
async def share_assistant(auth: AuthContext = Depends(get_auth_context)):
    if not auth.features.get("sharing_enabled"):
        raise HTTPException(status_code=403, detail="Sharing not enabled for this org")
    # Sharing logic...
```

**Using Organization Config:**
```python
from lamb.completions.organization_config import OrganizationConfigResolver

resolver = OrganizationConfigResolver(user_email)
openai_config = resolver.get_provider_config("openai")
api_key = openai_config.get("api_key")
```

> **Legacy patterns** (`get_creator_user_from_token`, `is_admin_user`) still exist for backward compatibility but **should not be used in new code**. All new endpoints should use `AuthContext`.

### 12.4 API Quick Reference

**Auth:**
| POST `/creator/login` | POST `/creator/signup` | GET `/creator/user/current` | GET `/creator/owi-session` |

**Assistants:**
| GET `/creator/assistant/list` | POST `/creator/assistant/create` | PUT `/creator/assistant/update` |

**Knowledge Bases:**
| GET `/creator/knowledgebases/user` | POST `/creator/knowledgebases/create` | POST `/{id}/upload` |

**Completions:**
| GET `/v1/models` | POST `/v1/chat/completions` |

**Admin:**
| GET `/creator/admin/users` | PUT `/creator/admin/users/{id}/status` |

---

## 13. Security Summary

### Data Isolation
- Organizations have independent data namespaces
- Users can only access resources in their organization
- Cross-organization access is prevented at data layer

### Authentication Security
- Passwords stored in LAMB database (`Creator_users.password_hash`), hashed with bcrypt (cost 12)
- LAMB-issued JWT tokens with expiration, validated via signature (no database round-trip)
- OWI mirror users have dummy passwords for programmatic chat handoff only
- Real passwords never stored in OWI

### API Security
- LAMB_BEARER_TOKEN for external completion API
- LAMB-issued JWT tokens for creator interface
- Rate limiting via reverse proxy (recommended)

### Best Practices
- Change default `LAMB_BEARER_TOKEN` in production
- Set `LAMB_JWT_SECRET` to a secure random value
- Use HTTPS in production (via Caddy/nginx)
- Rotate organization API keys periodically
- Review user access regularly

---

## 14. Troubleshooting

### Common Issues

**"401 Unauthorized" on all requests:**
- Check token is valid and not expired
- Verify `LAMB_JWT_SECRET` matches between token issuance and validation
- Verify user exists in LAMB `Creator_users` table

**Assistant not appearing in OWI:**
- Check assistant is published (`published = true`)
- Verify OWI model was created (`lamb_assistant.{id}`)
- Check group membership

**KB queries returning no results:**
- Verify documents were uploaded and processed
- Check collection ID is correct in assistant's `RAG_collections`
- Test query directly against KB server

**LTI launch failing (Student):**
- Verify OAuth signature matches
- Check consumer key/secret match
- Ensure `custom_assistant_id` is set

**LTI Creator launch failing:**
- Verify consumer key format: `{org_id}_{name}`
- Check OAuth signature validation in backend logs
- Ensure organization has `lti_creator` config set
- Check that organization is not the system organization

**Chat handoff to OWI failing:**
- Verify OWI mirror user exists (check OWI `user` table for matching email)
- Verify OWI is reachable at `OWI_BASE_URL`
- Check dummy password mechanism is working (LAMB can call OWI signin API)
- Check backend logs for OWI bridge errors

**Frontend not loading:**
- Check `static/config.js` has correct API URLs
- Verify backend is running on expected port
- Check browser console for CORS errors

### Debug Logging

Enable verbose logging:
```bash
GLOBAL_LOG_LEVEL=DEBUG
DB_LOG_LEVEL=DEBUG
API_LOG_LEVEL=DEBUG
```

---

## Related Documentation

| Document | Purpose |
|----------|---------|
| [.env.next.example](../../.env.next.example) | All environment variables |
| [native-09.md](../installation/native-09.md) | Current installation and development with hot reload |
| [deployLocal.md](../installation/deployLocal.md) | Earlier releases. Local Docker deployment |
| [deployNext.md](../installation/deployNext.md) | Earlier releases. Production deployment (Hetzner) |
| [migrating-to-lamb-next.md](../installation/migrating-to-lamb-next.md) | Earlier releases. Migrate from the legacy Docker stack |
| [deployment.apache.md](../installation/deployment.apache.md) | Earlier releases. Apache deployment |
| [deployment.nginx.md](../installation/deployment.nginx.md) | Earlier releases. Nginx deployment |
| [svelte-refactoring.md](../svelte-refactoring.md) | Frontend refactoring guide |

> Design docs, product requirements and detailed feature documentation
> (`lamb_architecture.md`, `prd.md`, `lti_landscape.md`, `chat_analytics_project.md`,
> `new_lamb_auth_tldr.md`, `projects/`, `features/`) live in the private enterprise repository.

---

## Support

- **GitHub:** https://github.com/Lamb-Project/lamb
- **Website:** https://lamb-project.org

---

*Maintainers: LAMB Development Team*  
*Last Updated: March 31, 2026*
*Version: 2.6*
