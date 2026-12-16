> **LAMB 0.9** uses a single web origin. Follow the [native installation guide](native-09.md) and [upgrade procedure](../native-student-chat-upgrade.md) for this release. The Open WebUI service, second domain and proxy headers below belong to earlier releases.

# LAMB NEXT — Autonomous Deployment Guide

This document is designed to be fed to an AI coding agent (like GitHub Copilot) that will autonomously deploy LAMB NEXT to a Hetzner Cloud server in production.

**Assumptions:**
- DNS is already configured (the agent should ask for domain/subdomain names, not set them up).
- Hetzner `hcloud` CLI is installed and authenticated on the local machine.
- An SSH public key is registered in Hetzner (the agent can check and add one if needed).
- The agent has access to the LAMB source repository.

---

## Phase 0: Gather Information (via `askQuestions`)

Before touching any infrastructure, the agent MUST collect these from the user using the `vscode_askQuestions` tool. Do NOT proceed until all answers are received.

### 0.1 — Server Configuration

| Question | Purpose | Options / Notes |
|----------|---------|-----------------|
| Server type | vCPU/RAM/disk sizing | `cpx22` (2 vCPU, 4 GB, 80 GB) for tests without Ollama; `cpx32` (4 vCPU, 8 GB, 160 GB) for small production; `cpx62` (16 vCPU, 32 GB, 640 GB) for production with Ollama |
| Server location | Datacenter | `hel1` (Helsinki), `nbg1` (Nuremberg), `ash` (Ashburn US) |
| SSH keys | Which hcloud SSH keys to add | e.g., `my-macbook`, `teammate-key` (can select multiple) |
| Server name | Label for the instance | e.g., `lamb-prod-01` |

### 0.2 — Domain Configuration

| Question | Purpose | Example |
|----------|---------|---------|
| Main LAMB domain | `LAMB_PUBLIC_HOST` / `LAMB_WEB_HOST` | `lamb.example.com` |
| OpenWebUI domain | `OWI_PUBLIC_HOST` | `owi.lamb.example.com` |
| ACME email | `CADDY_EMAIL` for Let's Encrypt | `admin@example.com` |

### 0.3 — API Keys & Secrets

| Question | Purpose | Default / Fallback |
|----------|---------|---------------------|
| OpenAI API key | `OPENAI_API_KEY` and `EMBEDDINGS_APIKEY` | Required unless using Ollama |
| OpenAI base URL | `OPENAI_BASE_URL` | `https://api.openai.com/v1` |
| OpenAI model | `OPENAI_MODEL` | `gpt-4o-mini` (the user may have a custom model name) |
| OpenAI model list | `OPENAI_MODELS` | Comma-separated, e.g., `gpt-4o-mini,gpt-4o` |
| Embeddings vendor | `EMBEDDINGS_VENDOR` | `openai` or `ollama` |
| Embeddings model | `EMBEDDINGS_MODEL` | `text-embedding-3-large` (OpenAI) or `nomic-embed-text` (Ollama) |
| Embeddings endpoint | `EMBEDDINGS_ENDPOINT` | `https://api.openai.com/v1` or `http://ollama:11434` |
| LAMB session signing secret | `LAMB_JWT_SECRET` | Generate with `openssl rand -hex 32` |
| KB token | `LAMB_KB_SERVER_TOKEN` and `LAMB_API_KEY` | Generate one value for this pair |
| LAMB bearer token | `LAMB_BEARER_TOKEN` | Should be a strong random string in production |
| Signup secret key | `SIGNUP_SECRET_KEY` | Strong random string in production |
| LTI secret | `LTI_SECRET` | Override in production |
| OpenWebUI session signing secret | `WEBUI_SECRET_KEY` | Generate independently of the LAMB session secret |
| OWI admin name/email/password | Bootstrap admin account for OpenWebUI | e.g., `Admin User` / `admin@example.com` / strong password |

For a migration, confirm which credentials to carry forward by variable name. Keep their values in the protected environment file or secret store.

### 0.4 — Feature Toggles

| Question | Purpose | Default |
|----------|---------|---------|
| Enable signup? | `SIGNUP_ENABLED` | `true` |
| Enable dev mode? | `DEV_MODE` | `true` for test, `false` for production |
| Enable Ollama? | Adds `--profile ollama` to compose | `false` |
| NVIDIA GPU host? | Adds `-f docker-compose.next.gpu.yaml` and builds OpenWebUI with CUDA (see Phase 5.4) | `false`. Standard Hetzner Cloud servers have no GPU. |
| Existing data? | Is this server replacing an old LAMB installation with data to migrate? | `yes` or `no`. If yes, see Phase 4.6. |

---

## Phase 1: Create the Hetzner Server

### 1.1 — Check SSH Keys

```bash
hcloud ssh-key list
```

If no key matches the local machine, add it:

```bash
# List local public keys
ls ~/.ssh/*.pub

# Add to Hetzner
hcloud ssh-key create --name "my-key-name" --public-key-from-file ~/.ssh/id_ed25519.pub
```

> **Insight:** Use MD5 fingerprints to match local keys to hcloud keys: `ssh-keygen -lf ~/.ssh/id_ed25519.pub -E md5`

### 1.2 — Check Available Server Types

```bash
hcloud server-type list
```

### 1.3 — Create the Server

```bash
hcloud server create \
  --name <server-name> \
  --type <server-type> \
  --image ubuntu-24.04 \
  --location <location> \
  --ssh-key <ssh-key-name-1> \
  --ssh-key <ssh-key-name-2> \
  --label project=lamb \
  --label environment=production
```

> **Insight:** Use `--ssh-key` multiple times to add more than one SSH key (e.g., the agent's own key + a teammate's key). All specified keys will be added to `/root/.ssh/authorized_keys` on the server. When the `lamb` user is created in Phase 2.2, those same keys are copied to the `lamb` user's authorized_keys.

Note the IPv4 address from the output. The agent should report it to the user.

---

## Phase 2: Install Dependencies on the Server

SSH as root:

```bash
ssh root@<server-ip>
```

### 2.1 — Install Docker + Docker Compose

```bash
apt-get update -qq && \
apt-get install -y -qq curl && \
curl -fsSL https://get.docker.com | sh
```

Verify:

```bash
docker --version
docker compose version
```

Expected: Docker 29+ and Docker Compose v5+.

### 2.2 — Create `lamb` User

Create a non-root user with Docker access and passwordless sudo:

```bash
useradd -m -s /bin/bash lamb && \
usermod -aG docker,sudo lamb && \
mkdir -p /home/lamb/.ssh && \
cp /root/.ssh/authorized_keys /home/lamb/.ssh/ && \
chown -R lamb:lamb /home/lamb/.ssh && \
echo "lamb ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/lamb
```

Verify:

```bash
id lamb           # should show uid, gid, groups=lamb,sudo,docker
groups lamb       # should include docker and sudo
```

Test Docker access as `lamb`:

```bash
su - lamb -c "docker ps"
```

> **Insight:** All subsequent steps (clone, env setup, compose) should be done as the `lamb` user, NOT root. 

---

## Phase 3: Clone the Repository

SSH as `lamb`:

```bash
ssh lamb@<server-ip>
```

Clone into `/opt/lamb`:

```bash
sudo mkdir -p /opt/lamb
sudo chown lamb:lamb /opt/lamb
git clone https://github.com/Lamb-Project/lamb.git /opt/lamb
```

> **Insight:** If the repo is private or the user wants a specific branch, ask. Default is `main` from the public repo.

---

## Phase 4: Create the `.env` File

The `.env` file lives at `/opt/lamb/.env` (same directory as `docker-compose.next.yaml`).

### 4.1 — Required Variables (compose fails if missing)

These MUST be set. The compose file uses `${VAR?error message}` syntax, so missing vars cause immediate failure.

| Variable | Affected Service | Example Value |
|----------|-----------------|---------------|
| `LAMB_WEB_HOST` | lamb | `https://lamb.example.com` |
| `LAMB_BACKEND_HOST` | lamb | `http://lamb:9099` (Docker service name, not domain) |
| `LAMB_BEARER_TOKEN` | lamb, OpenWebUI connection | Unique random bearer for the LAMB API |
| `LAMB_JWT_SECRET` | lamb | Unique signing secret, generated with `openssl rand -hex 32` |
| `WEBUI_SECRET_KEY` | openwebui | Independently generated session signing secret |
| `LAMB_KB_SERVER_TOKEN` / `LAMB_API_KEY` | lamb / kb | Same random KB token within this deployment |
| `LAMB_DB_PATH` | lamb | `/data/lamb` (path INSIDE container) |
| `OWI_PATH` | lamb | `/data/openwebui` (path INSIDE container) |
| `OPENAI_BASE_URL` | lamb | `https://api.openai.com/v1` |
| `OPENAI_MODEL` | lamb | `gpt-4o-mini` (or user's custom model) |
| `SIGNUP_SECRET_KEY` | lamb | Strong random string |
| `LAMB_LIBRARY_TOKEN` | lamb, library-manager | Independently generated token |
| `OWI_ADMIN_NAME` | lamb | `Admin User` |
| `OWI_ADMIN_EMAIL` | lamb | `admin@example.com` |
| `OWI_ADMIN_PASSWORD` | lamb | Strong password |

### 4.2 — Caddy/TLS Variables (required for production overlay)

| Variable | Affected Service | Example Value |
|----------|-----------------|---------------|
| `CADDY_EMAIL` | caddy | `admin@example.com` |
| `LAMB_PUBLIC_HOST` | caddy | `lamb.example.com` |
| `OWI_PUBLIC_HOST` | caddy | `owi.lamb.example.com` |

> **Insight:** `LAMB_PUBLIC_HOST` and `LAMB_WEB_HOST` are often the same hostname, but the former is used by Caddy for TLS routing and the latter by LAMB backend for redirect/callback URLs. The agent should ask for them separately but note they're typically the same value (one with `https://`, one without).

### 4.3 — KB Embeddings Variables

| Variable | Affected Service | Example (OpenAI) | Example (Ollama) |
|----------|-----------------|-------------------|-------------------|
| `EMBEDDINGS_VENDOR` | kb | `openai` | `ollama` |
| `EMBEDDINGS_MODEL` | kb | `text-embedding-3-large` | `nomic-embed-text` |
| `EMBEDDINGS_APIKEY` | kb | Same as `OPENAI_API_KEY` | (empty or Ollama key) |
| `EMBEDDINGS_ENDPOINT` | kb | `https://api.openai.com/v1` | `http://ollama:11434` |

### 4.4 — Optional but Recommended

```bash
OPENAI_API_KEY=sk-...           # if using OpenAI
OPENAI_MODELS=gpt-4o-mini,gpt-4o
LAMB_KB_SERVER=http://kb:9090   # default, can omit
LTI_SECRET=change-me
SIGNUP_ENABLED=true
DEV_MODE=false                  # false for production
GLOBAL_LOG_LEVEL=WARNING
# OWI_CUDA_VER=cu124            # NVIDIA GPU hosts only, see Phase 5.4
```

### 4.5 — Write the File

Create the deployment environment file with owner-only permissions.

```bash
umask 077
cat > /opt/lamb/.env << 'ENVEOF'
# ... all variables ...
ENVEOF
chmod 600 /opt/lamb/.env
```

> **Insight:** Use single-quoted `'ENVEOF'` (heredoc delimiter) to prevent shell variable expansion inside the file content. This is critical when the values contain `$` signs or backticks.

### 4.6 — Key Insights for the Agent

- **`LAMB_BACKEND_HOST`** is an INTERNAL Docker network URL (`http://lamb:9099`), NOT the public domain. The `lamb` part is the Docker Compose service name.
- **`OWI_BASE_URL`** likewise uses the Docker service name: `http://openwebui:8080`.
- **`LAMB_DB_PATH`** and **`OWI_PATH`** are paths INSIDE the container, not on the host. The defaults (`/data/lamb`, `/data/openwebui`) map to Docker named volumes.
- **`OPENAI_MODEL`** — if the user's existing `.env` has a non-standard model name (e.g., `gpt-5-mini`), use it. Don't second-guess; the user may have a custom endpoint.
- **API key reuse** — The user may want the same key for both `OPENAI_API_KEY` (lamb service) and `EMBEDDINGS_APIKEY` (kb service), or different keys. Ask explicitly.
- **`DEV_MODE`** — Set to `false` for real production, `true` for test/staging instances.

---

## Phase 4.5: Verify DNS Resolution (GATE — DO NOT SKIP)

> **CRITICAL:** This is a hard gate. If DNS does not resolve correctly, the stack WILL fail to obtain TLS certificates and the deployment will be broken. Do NOT proceed to Phase 5 until DNS checks pass.

### 4.5.1 — What the agent knows by now

At this point the agent has:
- The server's **IPv4 address** (from Phase 1.3)
- The **`LAMB_PUBLIC_HOST`** (e.g., `lamb.example.com`) — from Phase 0.2 / `.env`
- The **`OWI_PUBLIC_HOST`** (e.g., `owi.lamb.example.com`) — from Phase 0.2 / `.env`

### 4.5.2 — Check DNS resolution

Run from the agent's local machine (not the server):

```bash
dig +short <LAMB_PUBLIC_HOST>
dig +short <OWI_PUBLIC_HOST>
```

Or equivalently:

```bash
host <LAMB_PUBLIC_HOST>
host <OWI_PUBLIC_HOST>
```

### 4.5.3 — Evaluate results

| DNS result | Action |
|------------|--------|
| Both domains resolve to the server's IPv4 | ✅ Proceed to Phase 5 |
| One or both domains resolve to a **different IP** | 🛑 **STOP.** Tell the user: *"The domain(s) `<list>` currently resolve to `<old-ip>`, but the server is at `<new-ip>`. Please update the DNS A records for these domains before I can continue."* Offer to update DNS if the Namecheap skill or equivalent is available and the user has credentials. |
| One or both domains return **NXDOMAIN** (no records) | 🛑 **STOP.** Tell the user: *"The subdomain(s) `<list>` don't exist in DNS yet. Please create A records pointing to `<new-ip>` before I can continue."* Offer to help if tools are available. |
| DNS returns **multiple A records** (load balancing / round-robin) | ⚠️ Warn the user. Multiple A records mean Caddy's TLS challenge may hit a different server. Proceed only if the user confirms all IPs point to the same server. |

### 4.5.4 — If DNS is correct, double-check TTL

If the user just updated DNS, check if the old records might still be cached:

```bash
dig +short <domain> @8.8.8.8
```

If Google's resolver (8.8.8.8) returns the new IP, propagation is complete. If it returns the old IP, wait and retry (TTL is typically 1800s — check with `dig <domain>` for the exact TTL value).

### 4.5.5 — DNS check example

```bash
# Server IP (from Phase 1)
SERVER_IP="178.104.231.37"

# Check both domains
LAMB_IP=$(dig +short lamb.example.com)
OWI_IP=$(dig +short owi.lamb.example.com)

if [ "$LAMB_IP" != "$SERVER_IP" ]; then
  echo "FAIL: lamb.example.com → $LAMB_IP (expected $SERVER_IP)"
  exit 1
fi
if [ "$OWI_IP" != "$SERVER_IP" ]; then
  echo "FAIL: owi.lamb.example.com → $OWI_IP (expected $SERVER_IP)"
  exit 1
fi
echo "OK: Both domains resolve to $SERVER_IP"
```

> **Insight:** The agent MUST NOT proceed to Phase 5 until both domains resolve correctly. TLS certificates (Let's Encrypt via Caddy) require DNS to point to the server — without correct DNS, Caddy will fail the ACME challenge and the deployment will be unreachable over HTTPS (and may not start cleanly).

---

## Phase 4.6: Migrate Existing Data (GATE — Conditional)

> **Only execute this phase if the user answered `yes` to "Existing data?" in Phase 0.4. If this is a fresh server with no prior data, skip to Phase 5.**

If the server previously ran LAMB (old `docker-compose.yaml` stack), the old data lives at `/opt/lamb/lamb_v4.db`, `/opt/lamb/open-webui/backend/data/`, and `/opt/lamb/lamb-kb-server-stable/backend/data/`. The new stack uses named Docker volumes instead — the data must be copied across before launch.

Follow the step-by-step guide in **[migrating-to-lamb-next.md](./migrating-to-lamb-next.md)**. The migration covers:

1. Stopping the old stack
2. Creating named volumes with `docker compose up --no-start`
3. Copying the LAMB database into `lamb-data`
4. Copying OpenWebUI data into `openwebui-data`
5. Copying KB server data into `kb-data`
6. Verifying the copied data

> **Insight:** The `.env` file must already exist (Phase 4) before running the migration. The old project path is the same `/opt/lamb` — the migration copies data from the host filesystem into the new named volumes. Original files are not modified.

---

## Phase 5: Launch the Stack

### 5.1 — Pull Images and Start (Production with TLS)

```bash
cd /opt/lamb
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml up -d
```

> **Note:** The first run downloads ~3-4 GB of Docker images. This may take several minutes. The agent should run this in async mode with a generous timeout (≥300s).

### 5.2 — Without TLS (Test/Dev, port-based access)

```bash
docker compose -f docker-compose.next.yaml up -d
```

### 5.3 — With Ollama (local LLM inference)

```bash
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml --profile ollama up -d
```

### 5.4 — With CUDA/GPU (NVIDIA GPU hosts only)

On a host with NVIDIA GPUs and the NVIDIA Container Toolkit installed, add the GPU override file. It builds OpenWebUI with CUDA-enabled PyTorch and gives the `openwebui` and `ollama` containers access to all GPUs (equivalent to `--gpus=all`):

```bash
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml -f docker-compose.next.gpu.yaml up -d --build openwebui
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml -f docker-compose.next.gpu.yaml up -d
```

With Ollama + GPU, add `--profile ollama` to both commands.

**What the GPU override does:**
- Passes `USE_CUDA=true` to the OpenWebUI Dockerfile build, which installs CUDA-enabled PyTorch instead of CPU-only PyTorch
- Adds `deploy.resources.reservations.devices` with `driver: nvidia, count: all, capabilities: [gpu]` to the `openwebui` and `ollama` services

| Variable | Default | Description |
|----------|---------|-------------|
| `OWI_CUDA_VER` | `cu124` | PyTorch CUDA version index (e.g., `cu124` for CUDA 12.4, `cu130` for CUDA 13.0). CUDA drivers are backward-compatible, so `cu124` works on CUDA 13.x hosts. |

> **Insight:** `--build` is required. The image published at `ghcr.io/lamb-project/openwebui:latest` is CPU-only, and `USE_CUDA` / `OWI_CUDA_VER` are build arguments: without `--build`, Compose pulls the published image and the override only adds the GPU device reservation. The local build takes several minutes and needs memory (see Appendix C, Gotcha #11).

> **Insight:** Do NOT use the GPU override on hosts without NVIDIA GPUs — the stack fails to start because the `nvidia` device driver isn't available. The main `docker-compose.next.yaml` defaults to CPU-only and is safe for all platforms.

---

## Phase 6: Verify the Deployment

### 6.1 — Check Container Status

```bash
cd /opt/lamb
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml ps
```

All services should show `Up` and `healthy`:

| Container | Expected Status |
|-----------|----------------|
| `lamb-caddy-1` | Up (if using prod overlay) |
| `lamb-lamb-1` | Up (healthy) |
| `lamb-kb-1` | Up (healthy) |
| `lamb-openwebui-1` | Up (healthy) |

### 6.2 — Check Logs

```bash
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml logs -f --tail=50
```

Look for:
- Caddy: `serving initial configuration` (TLS certs obtained automatically on first HTTPS request)
- Lamb: `Uvicorn running on http://0.0.0.0:9099`
- OpenWebUI: `Uvicorn running on http://0.0.0.0:8080`
- KB: `Uvicorn running on http://0.0.0.0:9090`

### 6.3 — Verify HTTPS

Caddy obtains Let's Encrypt certificates on the first HTTPS request. Until DNS propagates and a request hits the server, certificates won't be issued. This is normal.

Once DNS resolves, visit:
- `https://lamb.example.com` — should show the LAMB creator interface
- `https://owi.lamb.example.com` — should show the OpenWebUI chat interface

### 6.4 — Connect OpenWebUI to the LAMB backend

`docker-compose.next.yaml` seeds this connection on a fresh installation: it starts OpenWebUI with `OPENAI_API_BASE_URL=http://lamb:9099/v1`, `OPENAI_API_KEY` set to `LAMB_BEARER_TOKEN`, and the Ollama API disabled (set `OWI_ENABLE_OLLAMA_API=true` in `.env` to enable it, `OWI_OPENAI_API_BASE_URL` to change the URL). OpenWebUI stores these values in its database the first time it starts, so they are **not** applied to an existing `openwebui-data` volume, and later changes to `.env` (including a rotated `LAMB_BEARER_TOKEN`) do not reach it.

**Do not skip the verification below**, and follow the manual steps when upgrading an existing installation. A healthy OpenWebUI container does not mean its model connection points to LAMB. An installation created before these variables were added may still show `https://api.openai.com/v1` under **Admin Panel → Settings → Connections**, with Ollama enabled even when no Ollama service was started.

1. Sign in to LAMB as the bootstrap administrator (`OWI_ADMIN_EMAIL` / `OWI_ADMIN_PASSWORD` from `.env`) and use the link to open OWI as admin. Open **Admin Panel → Settings → Connections**.
2. Under **OpenAI API**, leave the feature enabled. Replace the default `https://api.openai.com/v1` connection with **`http://lamb:9099/v1`**. The hostname `lamb` is the service name in `docker-compose.next.yaml`; use the actual backend service name if a custom Compose file changes it. This is an internal Docker URL, not `https://lamb.example.com`.
3. Set its **API Key** to the exact value of `LAMB_BEARER_TOKEN` in `/opt/lamb/.env`, and save. This is the token accepted by LAMB's OpenAI-compatible `/v1/chat/completions` API. It is **not** the upstream `OPENAI_API_KEY` used by LAMB to call OpenAI, nor `OWI_ADMIN_PASSWORD`. Do not print the token in logs or copy it into documentation.
4. If the deployment does not include Ollama, turn off **Ollama API** in the same Connections screen. If Ollama is intentionally enabled, configure its actual internal URL instead of leaving the default `http://host.docker.internal:11434` unverified.

Verify the result from OWI, not just from the LAMB container:

1. Reload **Connections** and confirm the saved OpenAI API URL is `http://lamb:9099/v1`, its API key is present, and Ollama is disabled when unused.
2. Publish a test assistant in LAMB. Refresh OWI's model list; it should expose a model named `lamb_assistant.<id>`. If there are no published assistants, an empty model list does not by itself indicate a connection failure.
3. Open the published assistant in OWI and send a short test prompt. A response confirms that OWI can call LAMB with the configured token. If model listing works but chat returns 401, check that the saved OWI key matches `LAMB_BEARER_TOKEN` in the running LAMB container.

For a separate network check from the OWI container, run:

```bash
cd /opt/lamb
docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml exec -T openwebui \
  python -c 'import urllib.request; print(urllib.request.urlopen("http://lamb:9099/v1/models", timeout=10).status)'
```

`200` confirms that OWI can reach the LAMB API over the Compose network. It does **not** prove that OWI saved the correct API key; the chat test above checks that.

---

## Phase 7: Day-to-Day Operations (Cheatsheet)

### Stop the stack
```bash
cd /opt/lamb && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml down
```

### Update images and restart
```bash
cd /opt/lamb && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml pull && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml up -d
```

### Update on a GPU host (CUDA hosts only)
```bash
cd /opt/lamb && git pull && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml -f docker-compose.next.gpu.yaml pull lamb kb library-manager && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml -f docker-compose.next.gpu.yaml up -d --build openwebui && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml -f docker-compose.next.gpu.yaml up -d
```
Do not `pull` the `openwebui` image on a GPU host: it would replace the locally built CUDA image with the published CPU-only one. If that happens, run the command above again to rebuild it.

### View logs
```bash
cd /opt/lamb && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml logs -f lamb
```

### Restart a single service
```bash
cd /opt/lamb && docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml restart lamb
```

### Back up
All persistent data is in the named volumes (`lamb-data`, `lamb-static`, `openwebui-data`, `kb-data`, `kb-static`, `library-manager-data`). `lamb-data` holds the LAMB database and the students' Supervised Assessment submissions (`/data/lamb/uploads/file-eval/`). Stop the stack and archive the volumes as a whole; see "Docker volumes" in `deployLocal.md`.

---

## Phase 8: Tear Down

### Delete the server
```bash
hcloud server delete <server-name>
```

### Delete by label (bulk cleanup)
```bash
hcloud server delete --selector project=lamb
hcloud server delete --selector temporary=true
```

---

## Appendix A: Complete `.env` Template

```bash
# ============================================================================
# LAMB NEXT — Production .env
# ============================================================================

# --- Required ---
LAMB_WEB_HOST=https://lamb.example.com
LAMB_BACKEND_HOST=http://lamb:9099
LAMB_BEARER_TOKEN=<random-lamb-api-bearer>
LAMB_JWT_SECRET=<random-lamb-session-secret>
LAMB_LIBRARY_TOKEN=<random-library-token>
WEBUI_SECRET_KEY=<random-openwebui-session-secret>
LAMB_KB_SERVER_TOKEN=<random-kb-token>
LAMB_API_KEY=<same-random-kb-token>
LAMB_DB_PATH=/data/lamb
OWI_BASE_URL=http://openwebui:8080
OWI_PATH=/data/openwebui
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
OPENAI_API_KEY=sk-...
SIGNUP_SECRET_KEY=<strong-random-string>
OWI_ADMIN_NAME=Admin User
OWI_ADMIN_EMAIL=admin@example.com
OWI_ADMIN_PASSWORD=<strong-password>

# --- Caddy / TLS (production overlay) ---
CADDY_EMAIL=admin@example.com
LAMB_PUBLIC_HOST=lamb.example.com
OWI_PUBLIC_HOST=owi.lamb.example.com

# --- KB Embeddings ---
EMBEDDINGS_VENDOR=openai
EMBEDDINGS_MODEL=text-embedding-3-large
EMBEDDINGS_APIKEY=sk-...
EMBEDDINGS_ENDPOINT=https://api.openai.com/v1

# --- Optional / Tweaks ---
OPENAI_MODELS=gpt-4o-mini,gpt-4o
LAMB_KB_SERVER=http://kb:9090
LTI_SECRET=change-me
SIGNUP_ENABLED=true
DEV_MODE=false
GLOBAL_LOG_LEVEL=WARNING

# --- CUDA / GPU (NVIDIA GPU hosts only, with docker-compose.next.gpu.yaml) ---
# OWI_USE_CUDA=true                 # set by the GPU override; only needed when building without it
# OWI_CUDA_VER=cu124
```

## Appendix B: Architecture Reference

| Service | Internal Port | Public URL (via Caddy) | Docker Image |
|---------|--------------|------------------------|--------------|
| `lamb` | 9099 | `https://lamb.example.com` | `ghcr.io/lamb-project/lamb:latest` |
| `kb` | 9090 | `https://lamb.example.com/kb/*` (proxied by Caddy) | `ghcr.io/lamb-project/lamb-kb:latest` |
| `openwebui` | 8080 | `https://owi.lamb.example.com` | `ghcr.io/lamb-project/openwebui:latest` |
| `caddy` | 80, 443 | Routes all traffic | `caddy:2.8` |

**Caddy routing (from `Caddyfile.next`):**
- `lamb.example.com/creator/*` → `lamb:9099`
- `lamb.example.com/api/*` → `lamb:9099`
- `lamb.example.com/lamb/*` → `lamb:9099` (preserve prefix)
- `lamb.example.com/kb/*` → `kb:9090` (strip prefix)
- `lamb.example.com/*` (everything else) → `lamb:9099` (SPA frontend)
- `owi.lamb.example.com` → `openwebui:8080`
- Old `/openwebui/*` paths on main domain → 301 redirect to OWI subdomain

## Appendix C: Known Gotchas

1. **Docker Compose version:** The `docker compose` (V2, no hyphen) command is required. The old `docker-compose` (V1) won't work. The Docker install script installs the Compose plugin by default.

2. **`.env` file location:** Must be in the same directory as `docker-compose.next.yaml` (`/opt/lamb/.env`). Docker Compose reads it automatically when running from that directory.

3. **Required variable failures:** Missing `?Set VARNAME` variables cause `docker compose` to fail with a clear error message. This is a fast-fail mechanism — the agent should double-check all required vars before running compose.

4. **TLS certificate timing:** Caddy obtains Let's Encrypt certificates on the first HTTPS request, not at startup. Until DNS propagates and port 443 is reachable from the internet, certificates won't be issued. The agent should NOT panic if certificates aren't present immediately.

5. **OpenWebUI startup race:** The `lamb` service has `depends_on: openwebui: condition: service_healthy`. OpenWebUI may take 30-60 seconds on first boot to initialize its database. The healthcheck prevents the race.

6. **Memory constraints:** With 4 GB RAM (cpx22), running all 4 containers (lamb + kb + openwebui + caddy) leaves little headroom. If the user reports crashes, upgrade to cpx32 (8 GB) or disable unused services.

7. **`DEV_MODE=true` implications:** When `DEV_MODE=true`, the backend exposes additional debug/admin endpoints. Set to `false` for any internet-facing production deployment.

8. **SSH into the server as `lamb`:** The `lamb` user has passwordless sudo and Docker access. For security, the agent should prefer using the `lamb` user for all operations after initial setup, avoiding root where possible.

9. **DNS is a hard prerequisite for TLS:** Caddy requires DNS to be correctly pointed at the server before it can obtain Let's Encrypt certificates. Launching the stack with incorrect DNS will result in TLS failures. Always verify DNS resolution (Phase 4.5) before starting the stack. If using the production overlay (`docker-compose.next.prod.yaml`), missing or incorrect DNS will cause Caddy to fail the ACME challenge and the site will be unreachable over HTTPS.

10. **`LAMB_KB_SERVER_TOKEN` and `LAMB_API_KEY` must match:** These are the same shared secret seen from two sides: LAMB uses it to talk to the KB server, the KB server uses it to validate requests. The production overlay requires both values explicitly. A mismatch causes KB create/update/delete to return 401, which triggers the frontend's session-expiry handler and logs the user out — even though their session is perfectly valid. The KB server's `/health` endpoint does NOT require auth (so health checks pass even with mismatched tokens), but `/collections` POST/PATCH/DELETE and all ingestion endpoints DO.
11. **OpenWebUI build may run out of memory:** This only applies when OpenWebUI is built on the server (`--build`, e.g. on GPU hosts); the default flow pulls a prebuilt image. The OpenWebUI Dockerfile bundles heavy dependencies (`pyodide`, `onnxruntime-web`) that can exceed Node.js's default ~2 GB heap during `npm run build`, causing `JavaScript heap out of memory`. LAMB's vendored `open-webui/Dockerfile` includes `ENV NODE_OPTIONS=--max-old-space-size=4096` to prevent this. That raises the heap limit to 4 GB, so the build needs a server with 8 GB of RAM or more; on a 4 GB server (cpx22) the build process can still be killed.

12. **GPU override is platform-specific:** `docker-compose.next.gpu.yaml` uses `driver: nvidia` for GPU access. This only works on hosts with NVIDIA GPUs and the NVIDIA Container Toolkit installed; on any other host, omit this file from the compose command. It also requires building OpenWebUI locally with `--build` (Phase 5.4), because the published image is CPU-only.

## Appendix D: Agent Workflow Checklist

The agent should follow this sequence and check off each step:

- [ ] **0.1** — Ask server type, location, name
- [ ] **0.2** — Ask main domain, OWI domain, ACME email
- [ ] **0.3** — Ask API keys, secrets, model names
- [ ] **0.4** — Ask feature toggles (signup, dev mode, Ollama, NVIDIA GPU host), existing data
- [ ] **1.1** — Check/register SSH key in Hetzner
- [ ] **1.3** — Create server, capture IPv4
- [ ] **2.1** — SSH as root, install Docker + Compose
- [ ] **2.2** — Create `lamb` user with Docker + sudo access
- [ ] **3** — SSH as `lamb`, clone repo to `/opt/lamb`
- [ ] **4** — Create `/opt/lamb/.env` with all collected variables
- [ ] **4.5** — Verify DNS: both LAMB_PUBLIC_HOST and OWI_PUBLIC_HOST resolve to server IP (GATE — STOP if incorrect)
- [ ] **4.6** — (If existing data) Migrate old data to named volumes following migration doc
- [ ] **5** — Run `docker compose -f docker-compose.next.yaml -f docker-compose.next.prod.yaml up -d` (with `--profile ollama` if needed; on NVIDIA GPU hosts follow Phase 5.4 instead)
- [ ] **6.1** — Verify all containers are Up and healthy
- [ ] **6.2** — Check logs for startup errors
- [ ] **6.3** — Report access URLs to user
- [ ] **6.4** — Configure OWI Connections for `http://lamb:9099/v1` with `LAMB_BEARER_TOKEN`; verify model listing and chat
- [ ] **6.5** — Verify `LAMB_KB_SERVER_TOKEN` == `LAMB_API_KEY` across containers

## Library import permissions

Review `setups.default.library.allowed_import_plugins` in each organization's
configuration before upgrading. An omitted key inherits the plugins enabled by
Library Manager. An empty list disables all plugin imports. A list of names
limits imports to those enabled names. Invalid values block plugin imports.
See the [organization settings and verification steps](../projects/lamb-library-integration.md).

## Optional: Moodle connector

The Moodle connector is disabled by default. To enable it (encryption key, organization settings, creator connection by token or QR image), follow [moodle-connector.md](./moodle-connector.md).


## Existing installations and security verification

- Generate separate random values for `LAMB_JWT_SECRET`, `WEBUI_SECRET_KEY`,
  `LAMB_BEARER_TOKEN` and the KB token. Generate values independently for each
  deployment with `openssl rand -hex 32`. The two KB variables,
  `LAMB_KB_SERVER_TOKEN` and `LAMB_API_KEY`, carry the same KB token in one
  deployment. Generate a separate value for `LAMB_LIBRARY_TOKEN`.
- An existing strong explicit `LAMB_JWT_SECRET` can be carried forward if it
  is separate from the other credentials and has no known exposure. If LAMB
  previously inherited an OpenWebUI key or used the historical default, set a
  fresh LAMB key and plan for users to sign back in. Changing
  `WEBUI_SECRET_KEY` also invalidates existing OpenWebUI sessions.
- With Caddy, Compose sets production mode, routes the LAMB bridge directly
  to `http://openwebui:8080`, and publishes only the proxy's HTTP and HTTPS
  ports. Set `OWI_PUBLIC_BASE_URL` to the browser-facing HTTPS URL. Use a
  recent Compose plugin that supports `!reset` and an image of LAMB that
  contains the startup checks and export fix. With a host-based
  [Apache](deployment.apache.md) or [Nginx](deployment.nginx.md) proxy, use the
  base Compose file with `LAMB_ENVIRONMENT=production` and set the same
  production credentials in its environment file. Keep upstream ports
  loopback-only and restrict direct access to the Docker network.
- Caddy removes both configured identity headers from public requests and
  denies `/api/v1/auths/signup`. For an existing OpenWebUI database, also
  turn off **Enable Sign Up** in the OpenWebUI admin settings. The saved
  value can take precedence over `ENABLE_SIGNUP=false` in Compose. Keep
  account provisioning through LAMB on the private link.
- Before a bearer rotation, identify every consumer of LAMB's API. Update
  the saved OpenAI-compatible connection in OpenWebUI and any external
  consumers when recreating LAMB with the new `LAMB_BEARER_TOKEN`. Test
  model listing and a chat generation, then verify the retired token is
  rejected on a route that requires the bearer. For a KB token rotation,
  update saved organization KB settings as well as Compose variables.
- After rollout, check Compose status, LAMB's `/status`, OpenWebUI's
  `/health`, and KB access through LAMB. Verify LAMB login and the session
  launch into OpenWebUI. Check that public signup returns HTTP 403 and that
  the OpenWebUI upstream port is unreachable externally.
- Keep existing export blocks on both `/creator/admin/organizations/{slug}/export`
  and `/api/creator/admin/organizations/{slug}/export` until the patched
  application has been verified through a private path. In a test organization,
  seed fictitious credentials, export as a system administrator, and check
  that the response contains the expected settings and resource counts with
  none of the fixture credentials. Exported settings omit integration
  endpoints, credentials, and unrecognized fields. Configure connections
  separately when applying those settings to a new organization.

## Startup overrides and administrator recovery

A normal restart preserves saved organization settings and existing administrator
passwords, names, enabled states and roles. Missing configuration fields are
initialized from supplied environment values or packaged defaults. Explicit saved
values such as `false`, an empty string or an empty list remain saved values.

To replace settings at startup, enable only the required group below. Every flag
is `false` by default. The scope is the system organization's default setup, except
for administrator accounts and the global LTI credential pair. Other organizations,
other named setups and existing assistants are unchanged.

| Flag suffix after `LAMB_STARTUP_OVERRIDE_` | Inputs applied when supplied |
|---|---|
| `ADMIN` | `OWI_ADMIN_EMAIL` identifies the recovery account; `OWI_ADMIN_PASSWORD` resets both LAMB and Open WebUI passwords. `OWI_ADMIN_NAME` is used only when creating a missing account. |
| `PROVIDER_CONNECTIONS` | `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OLLAMA_BASE_URL`; Google API key from `GEMINI_API_KEY` or `GOOGLE_API_KEY`, project from `GOOGLE_CLOUD_PROJECT` or `VERTEX_PROJECT_ID`, location from `GOOGLE_CLOUD_LOCATION` or `VERTEX_LOCATION`. First alias present wins, including an explicit empty value. |
| `MODELS` | `OPENAI_ENABLED`, `OPENAI_MODELS`, `OPENAI_MODEL`; `OLLAMA_ENABLED`, `OLLAMA_MODEL` (comma-separated catalog), `OLLAMA_DEFAULT_MODEL`; `VERTEX_ENABLED`, `GEMINI_MODELS`, `GEMINI_DEFAULT_MODEL`; `LLM_ENABLED`, `LLM_MODELS`, `LLM_DEFAULT_MODEL`; the `GLOBAL_DEFAULT_MODEL_PROVIDER`/`GLOBAL_DEFAULT_MODEL_NAME` and `SMALL_FAST_MODEL_PROVIDER`/`SMALL_FAST_MODEL_NAME` pairs. |
| `KNOWLEDGE_CONNECTIONS` | `LAMB_KB_SERVER`, `LAMB_KB_SERVER_TOKEN`, `LAMB_LIBRARY_SERVER`, `LAMB_LIBRARY_TOKEN`. Embedding models, collection defaults, import plugins and external service keys are preserved. |
| `FEATURES` | `SIGNUP_ENABLED`, `SIGNUP_SECRET_KEY`, `API_ACCESS_ENABLED`, `MCP_ENABLED`, `LTI_PUBLISHING_ENABLED`, `RAG_ENABLED`. |
| `ASSISTANT_DEFAULTS` | `LAMB_ASSISTANT_DEFAULT_` followed by `CONNECTOR`, `LLM`, `PROMPT_PROCESSOR`, `RAG_PROCESSOR`, `SYSTEM_PROMPT`, `PROMPT_TEMPLATE`, `RAG_PLACEHOLDERS`, `LAMB_HELPER_ASSISTANT`, `SURFER_SYSTEM_PROMPT` or `SURFER_PROMPT_TEMPLATE`. |
| `LTI_CREDENTIALS` | `LTI_GLOBAL_CONSUMER_KEY` and `LTI_GLOBAL_SECRET`, supplied together and nonempty. Existing LMS installations must use the same new credentials. LTI 1.3 registrations and signing keys are unaffected. |

Missing inputs leave fields unchanged, even with an override enabled. An explicitly
empty optional string clears that field; an empty model catalog becomes `[]`.
`RAG_PLACEHOLDERS` is a JSON array of strings; use `[]` to clear it. Boolean inputs
accept `true` or `false`, case-insensitively. Global and small/fast model pairs must
be supplied together; clear a pair by explicitly setting both values empty.
Administrator passwords and the global LTI credentials cannot be cleared. Invalid
values report the input name without its value and prevent startup from applying
the organization changes. Existing mandatory deployment inputs still apply.

Flags apply on **every restart until disabled**, including restarts of individual
workers. To recover access, set `LAMB_STARTUP_OVERRIDE_ADMIN=true` with the target
email and a nonempty password of at most 72 UTF-8 bytes, restart, verify access,
then set the flag back to `false`. Recovery enables the LAMB account, enables its
Open WebUI authentication record, restores administrator roles and enables password
authentication. Existing display names and organization membership are preserved;
the account becomes admin of its existing organization. Other administrators are
not renamed, removed or demoted. If one account record is missing it is created.
The two password hashes are updated together in an attached SQLite transaction:
ordinary SQL failures roll back both; SQLite WAL does not guarantee cross-database
atomicity after a host crash, so rerun recovery after such an interruption.

On first setup, the effective legacy global LTI pair is saved once, using `lamb`
for an omitted consumer key and `LTI_SECRET` as the legacy secret fallback. Further
restarts preserve that saved pair unless the LTI override is enabled.

Provider credentials and model policy are separate groups: rotating a key does
not reset model selection or enable a saved disabled provider. When the enabled
field is absent, a provider without its required connection credentials is seeded
as disabled unless an enabled flag is explicitly supplied. Current KB-screen connection fields take precedence
over legacy KB fields, including explicit empty values. Runtime provider and KB
requests use the saved organization settings; a cleared key does not fall back to
an environment credential.

The stock Compose file forwards the flags and optional inputs. Optional entries
without defaults preserve the difference between absent and empty values. Existing
Compose defaults are actual inputs in the container environment and therefore
participate in an enabled override; review them when enabling a group. Custom
Compose files must forward the selected variables too. Deployment URLs, worker
counts, timeouts, logging, maintenance, `DEV_MODE`, frontend toggles and signing or
encryption keys retain their normal deployment behavior.
