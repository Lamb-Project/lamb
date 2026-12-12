# Upgrade to native student chat

## Install the native release

For a fresh deployment, copy `.env.next.example` to `.env`. Set the public LAMB URL, administrator address and password, JWT and service secrets, and the providers the institution uses. The backend serves Creator and student chat on the same origin. On a populated deployment, retain the existing administrator address and follow the snapshot procedure below before starting the new writer.

```sh
docker compose --env-file .env -f docker-compose.next.yaml config --quiet
docker compose --env-file .env -f docker-compose.next.yaml up -d --build
```

Open the configured LAMB URL. Teachers create a chat activity from the existing LMS tool, choose its assistants and select whether conversation review and student identification are enabled. Learners can revisit, rename and archive their conversations. The teacher dashboard and delegated LEGATUS retain access to archived chats under those activity settings.


LAMB serves student conversations in the existing LTI app at `/m/chat/student`. Teachers assign assistants in activity setup. At creation they choose whether to review transcripts and whether the dashboard and delegated LEGATUS analysis may identify their originators. A student can archive and restore conversations. Archived conversations remain available to authorized reviewers. Old activities default to withholding the originator’s account identity.

## Rehearse on a copy

1. Record the deployed revision, LMS registration, publication keys, authorized direct users, upload storage and current activity totals. Keep the existing LTI URLs, signing credentials and registration records. Transfer the existing administrator settings to `LAMB_ADMIN_EMAIL`, `LAMB_ADMIN_NAME` and `LAMB_ADMIN_PASSWORD`. Preserve the installation's existing startup override policy.
2. Quiesce writes to LAMB, Open WebUI and associated storage to establish one cutoff. Preserve the last accepted message. On copied or stopped stores, run the commands below. The SQLite backup API includes committed WAL changes. Also retain deployment configuration and a restorable copy of any external storage needed by courses.
3. Start the new backend against **the restored copy** of the LAMB directory to apply its ordinary schema migrations. Stop it while importing. The legacy database and uploads are migration inputs. The native runtime reads the LAMB store.
4. Run the converter first in preview mode. It checks recorded activity enrollment, assistant assignments and organization scope. A stable source ID identifies this installation on retries. Exit code 2 reports records requiring review. An apply run can import resolved records and leave unresolved source records in the snapshot.
5. For direct memberships, `--account-map` accepts a reviewed JSON object mapping a historical WebUI user ID to an existing native account ID. Verify this binding with installation records. The converter separately checks organization, account address, publication and legacy model/group read grants. Import receipts preserve subsequent administrator revocations on retry.
6. Publication-only conversations may lack the original course resource and LMS subject. Use `--publication-map` only with evidence from that LMS. Key each entry by the historical conversation ID and supply `webui_user`, integer `legacy_id` from the LAMB LTI users table, `publication`, `installation`, `resource` and `subject`. The converter verifies the mapping against both stores and binds history to the same scope as a verified launch. Contradictory records remain available for review in the original snapshot.
7. Compare activity, assistant, enrollment, conversation, message and attachment totals. Open original LMS links as a student and teacher, continue a migrated branch, retrieve an attachment and confirm review permissions. Rerun the same import and reconcile the already-imported counts. Examine outstanding exceptions before deciding on cutover.

```sh
python3 backend/scripts/snapshot_student_chat.py backup --lamb /copy/lamb-data \
  --webui /copy/openwebui-data /backup/pre-native
python3 backend/scripts/snapshot_student_chat.py verify /backup/pre-native
python3 backend/scripts/snapshot_student_chat.py restore /backup/pre-native /rehearsal/stores
python3 backend/scripts/migrate_student_chats.py --webui-db /backup/pre-native/webui/webui.db \
  --uploads /backup/pre-native/webui/uploads --lamb-db /rehearsal/stores/lamb/lamb_v4.db \
  --source-id campus-installation
```

Use `--report NEW_FILE.jsonl` for the private reconciliation ledger. Each row gives the source ID, mapped native ID, activity and assistants, source and destination message and attachment counts, or the reason for review. The final completion record distinguishes a finished run from an interrupted one. Compare the counts before opening traffic.

Add `--apply` to the last command to write accepted records. Supply `--prefix` when the installation uses a custom table prefix. The snapshot tool accepts an additional exported directory with `--external`. External object references, unavailable files, mismatched owners and ambiguous multi-assistant conversations need separate reconciliation. Keep the original stores until that work and the institution’s retention requirements are satisfied.

## Switch and restore

At the final write cutoff, take a new paired snapshot and rehearse the same checks against it. Keep traffic closed while comparing permissions, including archived chats and both attribution settings. Direct the existing course URLs to the verified native installation. The deployment no longer starts Open WebUI.

To roll back, quiesce the native writer and snapshot native changes first. Restore the original snapshot into fresh directories, point the previous release at those directories and verify the last pre-cutoff conversation and its files before reopening. Messages written after cutover belong to the native store. Preserve and reconcile them separately before switching back. Restoring an old snapshot alone cannot carry those messages across.

### Password logins on installations predating native authentication

When an existing password user still depends on the historical credential store, verify the historical WebUI account and the corresponding native account against the institution’s records. Supply that reviewed mapping separately with `--password-map PATH`, using the same JSON object format as `--account-map`. Run the preview and reconcile the credential counts before applying it to the restored copy. Only a matching active source login and an enabled native password account with an empty password hash qualify. An existing native hash takes precedence. The receipt prevents a later rerun from restoring a password that an administrator has cleared. Keep the mapping and source file with the protected backup.
