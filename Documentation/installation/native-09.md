# Install LAMB 0.9 from a checkout

This guide covers a fresh Compose installation. **For an existing service, first follow the [backup and migration procedure](../native-student-chat-upgrade.md).** Keep the original credentials, project name, volume names and database prefix. Start with a restored copy in a separate project. A different project can present an empty database.

## First installation

Use a clean checkout of the intended release, Python 3.9 or later and Docker Compose V2 with support for the production overlay's `!reset` directive. Run the following in the project root.

```sh
bash scripts/setup.sh
bash scripts/deploy-native.sh --expected-revision "$(git rev-parse HEAD)"
```

Setup asks for the public URL, initial administrator, credentials and first model provider. A blank password or bearer secret generates a fresh one. Setup creates only the root `.env` and refuses to replace an existing file. Store a protected backup. The backend generates the browser configuration at startup. There is one public origin for Creator, chat and assessment.

The local default is `http://localhost:9099`. For an unattended local installation, `bash scripts/setup.sh --defaults --port 7099 --admin-email teacher@example.org` generates credentials and defers model selection. Review the file before starting. Use a URL reachable by the LMS and browser for classroom launches. A local loopback URL is suitable for testing on the same machine.

The deploy command builds the LAMB, KB and Library images from the checkout, tags them with its full commit ID, starts this project and checks the running images and pages. It takes the project name from Compose unless you specify `-p NAME`. Use the same `--env-file PATH`, project name, `--production`, `--gpu` and any additional `-f FILE` arguments for deployment and verification. Additional files follow the base and optional overlays.

## HTTPS

Point one hostname at the server. For the supplied Caddy overlay, make ports 80 and 443 available. For example, on a fresh host with a real hostname and address substituted for the examples, run

```sh
bash scripts/setup.sh --production --url https://lamb.example.org --admin-email admin@example.org
bash scripts/deploy-native.sh --production
```

The overlay exposes the proxy, removes the host bindings for the application services and enables production settings. When using an existing host proxy instead, use the base file, set the two public URLs to the HTTPS origin and set `LAMB_ENVIRONMENT=production`. Retain the generated JWT and matching KB secrets. Keep the application ports on loopback. Forward the complete LAMB origin to the local LAMB port, preserving the public host and scheme and allowing streamed responses. If you publish the KB API at `/kb/`, use the same path handling as [Caddyfile.next](../../Caddyfile.next).

## Verify the selected project

```sh
bash scripts/verify-deployment.sh --expected-revision "$(git rev-parse HEAD)"
```

For Caddy, include `--production` in that command. The check compares the revision labels on the running images, checks the LAMB status and three packaged pages, then reaches KB and Library from LAMB. It uses the project network even when there are no host ports. The check can run without an expected revision to inspect an older deployment. That mode cannot certify a specific commit. Also check the public URL, sign-in and an LMS launch through your actual proxy. Record the full image IDs printed by verification before a migration.

The remote test workflow expects an already installed native project in `/opt/lamb-test` with its configured `.env`. The repository variables `LAMB_TEST_PROJECT` and `LAMB_TEST_OVERLAY` select its project and an optional server-side override. Confirm the test host’s layout and proxy before selecting them. The workflow stops if the native service is missing or the checkout no longer matches the triggering commit. A server using the historical `backend` service needs a separate migration rehearsal.

## First administrator session

1. Sign in with the address and password in `.env`. Confirm the system organization and its administrators.
2. In organization settings, verify the provider endpoint, allowed models and default chat model. Keep externally hosted services disabled until the institution has approved their use. If you chose **later**, finish configuration here.
3. For the bundled Ollama server, setup enables the `ollama` profile. Install the selected chat and embedding models on that server. A remote Ollama URL must be reachable from the containers. KB embeddings have their own endpoint and model settings.
4. Save a small assistant and try a question. Upload a test document to a KB, wait for indexing and check retrieval before inviting teachers. Use synthetic data for these checks.
5. Configure LMS registration and secrets separately. Sign-up and direct learner password sign-in default to off. Decide which organization features are appropriate for the teachers who will use them.

Normal restarts keep saved values. For recovery, consult [startup overrides and administrator recovery](deployNext.md#startup-overrides-and-administrator-recovery). Apply only the required override group, then disable it after checking the result. Preserve the Moodle encryption key when moving an existing installation.

## Development

For hot reload use the development overlay with a separate local project and test data.

```sh
docker compose --env-file .env -p lambdev -f docker-compose.next.yaml -f docker-compose.next.dev.yaml up -d --build
```

Vite serves the development page on port 5173. The installed images and internal page checks above apply to a packaged deployment. Bind-mounted code can differ from its image revision.
