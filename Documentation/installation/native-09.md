# Install native LAMB from a checkout

This guide covers a fresh Compose installation. **For an existing service, first follow the [backup and migration procedure](../native-student-chat-upgrade.md).** Keep the original credentials, project name, volume names and database prefix. Start with a restored copy in a separate project. A different project can present an empty database.

## First installation

Use a clean checkout of the intended release, Python 3.9 or later and Docker Compose V2 with support for the production overlay's `!reset` directive. Run the following in the project root.

```sh
bash scripts/setup.sh
bash scripts/deploy-native.sh --expected-revision "$(git rev-parse HEAD)"
```

Setup asks for the public URL, initial administrator, credentials and first model provider. A blank password or bearer secret generates a fresh one. Setup creates only the root `.env` and refuses to replace an existing file. Store a protected backup. The backend generates the browser configuration at startup. There is one public origin for Creator, chat and assessment.

The local default is `http://localhost:9099`. For an unattended local installation, `bash scripts/setup.sh --defaults --port 7099 --admin-email teacher@example.org` generates credentials and defers model selection. Review the file before starting. Use a URL reachable by the LMS and browser for classroom launches. A local loopback URL is suitable for testing on the same machine.

The deploy command builds the LAMB image from the checkout, tags it with the full commit ID, starts this project and checks the running image and pages. Libraries and Knowledge Bases run inside LAMB. If this project has the volumes of the old KB Server, the command also builds and starts that service. A new installation never has it. It takes the project name from Compose unless you specify `-p NAME`. Use the same `--env-file PATH`, project name, `--production`, `--gpu` and any additional `-f FILE` arguments for deployment and verification. Additional files follow the base and optional overlays.

## School settings

Setup can generate the initial administrator password. For a production password you supply, use at least 12 characters and at most 72 UTF-8 bytes. Choose a value different from the example or the administrator email. Setup checks the same rule as backend startup before writing the file.

The Compose service forwards the following optional settings to LAMB. Omit a setting to keep the application default.

| Setting | Purpose |
|---|---|
| `LAMB_PUBLIC_BASE_URL` | Public origin for LTI links, for example `https://lamb.example.edu`. Match the registration. |
| `LAMB_NOTEPAD_MAX_PAGES` | Page allowance per notepad. The default is 100. |
| `LAMB_NOTEPAD_MAX_PAGE_TOKENS` | Token allowance per page. The default is 2,000. |
| `LAMB_FRONTEND_BASE_URL`, `LAMB_FRONTEND_LAMB_SERVER` | Creator API path and server used in browser configuration. Leave the server unset to follow Creator through a proxy prefix. An explicit empty value selects the browser’s origin. Use a separate URL only for a split deployment. |
| `LAMB_ENABLE_DEBUG` | Browser diagnostics. Leave disabled for normal teaching. |

After a change, recreate the application container with the same project and environment file. The packaged client lives in `/app/frontend/build`. A school upgrading from an earlier release may have an obsolete client in the static volume. The old `/static/frontend` URL stays unavailable and the files remain on disk. Existing school assets take precedence over packaged images, styles, Markdown and JSON.

## HTTPS

Point one hostname at the server. For the supplied Caddy overlay, make ports 80 and 443 available. For example, on a fresh host with a real hostname and address substituted for the examples, run

```sh
bash scripts/setup.sh --production --url https://lamb.example.org --admin-email admin@example.org
bash scripts/deploy-native.sh --production
```

The overlay exposes the proxy, removes the host bindings for the application services and enables production settings. When using an existing host proxy instead, use the base file, set the two public URLs to the HTTPS origin and set `LAMB_ENVIRONMENT=production`. Retain the generated secrets. Keep the application ports on loopback. Forward the complete LAMB origin to the local LAMB port, preserving the public host and scheme and allowing streamed responses. If you publish the KB API at `/kb/`, use the same path handling as [Caddyfile.next](../../Caddyfile.next).

## Update a native installation

Use this route if the school already runs native student chat with the standard named Compose volumes: five with the old KB Server, three without it. For a school still using Open WebUI, start with [the paired backup and history conversion](../native-student-chat-upgrade.md#rehearse-on-a-copy). Follow that route for older 0.7 and 0.8 installations that still use the separate chat store.

Before switching traffic, [check clients and model settings](../native-student-chat-upgrade.md#check-clients-and-model-settings) on the rehearsal copy.

Plan a maintenance window. Record the previous revision, project name, env file, overlays and image IDs. Back up these settings, the secrets and any additional stores separately. Allow room for all the volumes and a second copy of the main database. Keep an independent backup away from this host. Stop incoming work, scheduled jobs and any other writers. First rehearse the update with a restored school.

From the clean checkout on the Docker host, use the same project and overlay options as the installation. For example, for an existing production project named `campus` with Caddy, run

```sh
bash scripts/deploy-native.sh --production --existing -p campus \
  --expected-revision "$(git rev-parse HEAD)" --backup-dir /srv/private/lamb-recovery
```

The `--existing` check requires the previous LAMB container to exist, including a stopped container. It guards against a mistaken project name. If the project was taken down and only volumes remain, stop and confirm all the volume names and the restore plan. The normal deployment command also detects existing volumes.

The deploy script builds the images before interrupting the school. It checks the configured and installed storage paths, then stops LAMB and the old KB Server if there is one. When upgrading from a release with a separate `library-manager` container, it stops that container too. LAMB takes over its volume and the old container stays stopped. A temporary offline container reads the stores through read-only volume mounts. It checks the main SQLite copy, verifies file checksums and prints the host directory. The default parent is `~/.local/state/lamb/backups`. Preserve the printed copy even after verification succeeds.

| Snapshot directory | Contents |
|---|---|
| `lamb` | LAMB database, private files and other data in `/data/lamb` |
| `lamb-static` | LAMB static files |
| `kb-data` | Data of the old KB Server, where it exists |
| `kb-static` | Files of the old KB Server, where it exists |
| `library-manager-data` | Library database and imported documents, used by LAMB at `/data/library` |

A bind mount, a volume subdirectory, an extra nested mount, a changed data location or a partial set of volumes requires a separate offline backup and rehearsal. Include separately hosted storage. For a custom deployment, use its own deployment procedure. Calling Compose directly skips the deployment script’s backup. It also leaves out the old KB Server unless you add `--profile old-kb`.

The old KB Server only answers for the assistants that still use it. LAMB 1.2 removes it. Until then their owners can move them to a new Knowledge Base.

Keep the installed `LAMB_DB_PREFIX`, including an empty prefix. Before replacing the old containers, the installer checks that prefix and the existing assessment links on the verified copy. It checks the activity for each submission and the upload for each student record and grade. If the records cannot be matched, keep the backup. Confirm the prefix and the original course records with the school. Do not assign an orphan submission to a new activity by guessing its ID. These checks cover known prerequisites for the assessment repair. Rehearse the full upgrade separately.

If making or checking the copy fails, deployment stops and tries to restart just the services that were running. Check their status. If the new release has already started and fails verification, keep traffic closed. Save the new state before attempting [recovery](../native-student-chat-upgrade.md#recover-a-native-school).

## Verify the selected project

```sh
bash scripts/verify-deployment.sh --expected-revision "$(git rev-parse HEAD)"
```

For Caddy, include `--production` in that command. The check compares the revision labels on the running images, checks the LAMB status and three packaged pages, then reaches the old KB Server from LAMB where it exists. It uses the project network even when there are no host ports. The check can run without an expected revision to inspect an older deployment. That mode cannot certify a specific commit. Also check the public URL, sign-in and an LMS launch through your actual proxy. Record the full image IDs printed by verification before a migration.

The remote test workflow expects an already installed native project in `/opt/lamb-test` with its configured `.env`. The repository variables `LAMB_TEST_PROJECT` and `LAMB_TEST_OVERLAY` select its project and an optional server-side override. Confirm the test host’s layout and proxy before selecting them. The workflow stops if the native service is missing or the checkout no longer matches the triggering commit. A server using the historical `backend` service needs a separate migration rehearsal.

## First administrator session

1. Sign in with the address and password in `.env`. Confirm the system organization and its administrators.
2. In organization settings, verify the provider endpoint, allowed models and default chat model. Keep externally hosted services disabled until the institution has approved their use. If you chose **later**, finish configuration here.
3. For the bundled Ollama server, setup enables the `ollama` profile. Install the selected chat and embedding models on that server. A remote Ollama URL must be reachable from the containers. Knowledge Bases have their own endpoint and model settings for embeddings.
4. Save a small assistant and try a question. Import a test document into a Library, add it to a Knowledge Base and try a question there before inviting teachers. Use synthetic data for these checks.
5. Configure LMS registration and secrets separately. Sign-up and direct learner password sign-in default to off. Decide which organization features are appropriate for the teachers who will use them.

Normal restarts keep saved values. For recovery, consult [startup overrides and administrator recovery](deployNext.md#startup-overrides-and-administrator-recovery). Apply only the required override group, then disable it after checking the result. Preserve the Moodle encryption key when moving an existing installation.

## Development

For hot reload use the development overlay with a separate local project and test data.

```sh
docker compose --env-file .env -p lambdev -f docker-compose.next.yaml -f docker-compose.next.dev.yaml up -d --build
```

Vite serves the development page on port 5173. The installed images and internal page checks above apply to a packaged deployment. Bind-mounted code can differ from its image revision.
