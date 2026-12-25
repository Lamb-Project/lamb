# Upgrade to native student chat

## Install the native release

For a fresh deployment use [the native installation guide](installation/native-09.md). If the school already uses native chat, follow [the existing project procedure](installation/native-09.md#update-a-native-installation) and the [native recovery checks](#recover-a-native-school). If the school still uses Open WebUI, follow the paired rehearsal below. Retain the administrator address and keep both original stores intact.

LAMB serves Creator, chat and assessment on the same origin. Students enter course chat at `/m/chat/student` and can archive and restore conversations. Before opening the course, check the review and identification choices with the teacher. The learning activity dashboard may show students’ course display names when the teacher chose named review and the LMS supplied them. Creator’s assistant activity, exports and LEGATUS analysis use anonymous account labels. The assistant owner and teachers sharing that assistant can read its history, including archived conversations. The words people type may identify them.

## Check clients and model settings

Use a restored copy and synthetic material. Record the current choices before you change the school.

1. **External applications.** Try a normal reply and a streamed reply with the client that the school actually uses. Both `/v1/chat/completions` and `/chat/completions` return HTTP 400 for unsupported fields that older installations could ignore. Check `error.param` for the field name. Remove unsupported options such as `temperature`, `max_tokens`, `user`, `seed` and `tools` from the request. The teacher controls the temperature preset in Creator. If the application depends on an unsupported option, agree on the change before switching traffic.
2. **Ollama.** In each organization, review **Ollama context windows** for the exact model IDs, including tags and fallback models. A blank field sends `options.num_ctx` of **4,096 tokens** even when the server default is larger. If a lesson previously used a larger window, set a supported value explicitly. Include instructions, retrieved text, files, conversation and the reply in the budget. Check a representative long lesson with an instruction only in the system prompt. Confirm that the reply follows it and the host has enough memory.
3. **Creator command line.** Install the client from the same checkout as the server. Check that an edit to vision leaves the intended model in place. The [client upgrade instructions](../lamb-cli/README.md#when-upgrading-the-server) explain how to restore a role if an older client changed it.

For a minimal request, replace `lamb_assistant.7` with an assistant the test key can use. Send this JSON with the authorized key. Repeat with `"stream": true` added to the top level.

```json
{"model":"lamb_assistant.7","messages":[{"role":"user","content":"Hello."}]}
```

See [supported request fields](../backend/lamb/completions/README.md#public-chat-request-fields) and [per-model context settings](../backend/lamb/completions/README.md#ollama-context-windows-for-assistant-chat).

## Recover a native school

Use the snapshot path printed by the deployment script. Run these commands as an operator with access to the private backup. Replace the sample paths. The destination must be new.

```sh
python3 backend/scripts/snapshot_student_chat.py verify /backup/campus/snapshot
python3 backend/scripts/snapshot_student_chat.py restore /backup/campus/snapshot /rehearsal/stores
```

For a manual copy with all writers stopped, arrange the store directories under one private root using [the documented names](installation/native-09.md#update-a-native-installation). Create a separate snapshot with

```sh
python3 backend/scripts/snapshot_student_chat.py backup --native-root /copy/stores /backup/campus/snapshot
```

An installation that never had the old KB Server has no `kb-data` and `kb-static`. Add `--without-old-kb`.

Allow extra temporary space beside the snapshot for the largest SQLite database and its transaction log. When the main database needs its write-ahead log or rollback journal, the tool copies them to a private working directory first. SQLite can then recover the last committed work without writing to the original volume. Keep all writers stopped throughout the copy.

The restore command verifies and recreates directories. Provision one new volume for each directory in a separate project, copy each directory to its corresponding volume and check ownership for each service. Keep the restored project off the live network. Use the recorded settings, credentials and database prefix. Start the previous revision first. Compare the last pre-cutoff message and file, counts, a teacher login, a course launch and the gradebook with the inventory. Then rehearse the intended revision on a second restored copy. Do not mount the original snapshot as a live volume.

The backend requires an explicit absolute `LAMB_DB_PATH` outside public static files. The supplied Compose file sets `/data/lamb`. When a populated file database needs migrations or a legacy version identity repair, startup also creates a private directory under `LAMB_DB_PATH/pre-migration/`. It holds a verified `lamb_v4.db` and a `manifest.json` with the checksum and planned versions. This copy covers SQLite only. Restoring it without matching files can leave a school inconsistent.

A `prepared` receipt records the plan. Check `schema_version` on a copy if startup stopped or the receipt could not be updated. A `committed` receipt records a successful migration commit. Check any `conversation_adjustments` against the older snapshot, including alternate messages and attachments omitted from the selected conversation path. Investigate any count of enabled Creator accounts without a local password before reopening sign-in. Verify the affected accounts through the institution before restoring access.

## List what the installation holds

Before moving to 1.0, list the Knowledge Bases, Libraries, uploaded files and assistants of the installation, and what needs a person to look at it. Run this on a verified snapshot.

```sh
python3 backend/scripts/inventory_sources.py /backup/campus/snapshot --output /private/inventory.json
```

It needs only Python. It reads the snapshot and changes nothing in it. No service starts and no model is called. Two runs on the same snapshot give the same report. Add `--prefix` when the installation uses its own `LAMB_DB_PREFIX`. Add `--kb-address` when organizations reach the installation's KB server through another address.

The screen shows the totals. The file lists every object by its ID, either `ready` or `review` with the reasons. Names, email addresses, course text, web addresses and credentials are left out. The IDs still point to real people and courses, so keep the file with the backup.

| Reason | What to check |
|---|---|
| `not_registered_in_lamb` | A Knowledge Base or Library exists, but no LAMB account owns it. |
| `on_another_kb_server` | The organization uses its own KB server. Take a copy of that server too. |
| `original_missing`, `original_changed` | The uploaded file is gone, or its size is different from the recorded one. |
| `original_replaced_by_preview` | An uploaded web page was overwritten by its own preview. Ask the teacher for the page. |
| `passages_edited` | The Knowledge Base says something that the file does not. |
| `passages_without_a_file` | Text exists only inside the Knowledge Base. |
| `passage_count_differs` | The file has more or fewer passages than its import recorded. |
| `knowledge_base_missing`, `file_missing` | An assistant points to a source that is not in this copy. |
| `custom_retrieval`, `custom_importer`, `external_hook` | The installation has its own code here. It needs a decision. |

## Rehearse on a copy

1. Record the deployed revision, LMS registration, publication keys, authorized direct users, upload storage and current activity totals. Keep the existing LTI URLs, signing credentials and registration records. Transfer the existing administrator settings to `LAMB_ADMIN_EMAIL`, `LAMB_ADMIN_NAME` and `LAMB_ADMIN_PASSWORD`. A server that still has only the `OWI_ADMIN_*` names does not start. In production the password must have 12 characters or more and must not be one of the defaults that earlier guides and scripts printed; the server refuses to start otherwise. Preserve the installation's existing startup override policy.
2. Quiesce writes to LAMB, Open WebUI and associated storage to establish one cutoff. Preserve the last accepted message. On copied or stopped stores, run the commands below. The SQLite backup API includes committed WAL changes. Each snapshot database is stored as one self-contained file in rollback-journal mode, so it may be opened read-only, as the converter does, without invalidating the snapshot. `verify` and `restore` reject changed, missing and unknown files. Empty SQLite side files (`-wal`, `-shm`, `-journal`) left beside a snapshot database by a reader are reported as a note and never restored. A side file that holds writes fails both commands: take a new snapshot from the original stores. LAMB returns its restored database to WAL mode when it starts. Also retain deployment configuration and a restorable copy of any external storage needed by courses.
3. Start the new backend against **the restored copy** of the LAMB directory to apply its ordinary schema migrations. Before importing, verify the restored project and expected revision with [the internal service checks](installation/native-09.md#verify-the-selected-project). Stop it while importing. The legacy database and uploads are migration inputs. The native runtime reads the LAMB store.
4. Run the converter first in preview mode. It checks recorded activity enrollment, assistant assignments and organization scope. A stable source ID identifies this installation on retries. Record it with the snapshot and reuse it on every run, previews included. The destination remembers each source ID it holds import receipts for. Given a different one, the converter writes nothing, lists the known IDs and exits with code 3, because a retyped ID would import every conversation a second time. Pass `--additional-source` only to merge a second installation into the same destination. Exit code 2 reports records requiring review. An apply run can import resolved records and leave unresolved source records in the snapshot.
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

Add `--apply` to the last command to write accepted records. Supply `--prefix` when the installation uses a custom table prefix. The snapshot tool accepts an additional exported directory with `--external`. External object references, unavailable files, mismatched owners and ambiguous multi-assistant conversations need separate reconciliation. Keep the original stores until that work and the institution’s retention requirements are satisfied.

### Check supervised assessment history

Keep the original `LAMB_DB_PREFIX` when upgrading. A historical startup defect could leave the assessment tables pointing at an unprefixed `lti_activities` even though the course activities live under the configured prefix. On the rehearsal copy, compare submissions, student links, reviewed grades and Moodle delivery receipts before and after the first two startups. Check that the corresponding files remain in private storage. A clean foreign key check alone cannot detect missing rows.

The repair handles the known unprefixed reference in a transaction. It preserves the deployed table definitions, indexes, triggers and rows. The new activity must exist and be a supervised assessment. If two possible parent tables exist for populated records, links disagree or verification fails, startup stops. Keep the original and the backup intact. Confirm the configured prefix and match each affected record to its actual organization, course and resource link on a copy before trying again. Never choose between two schools by a coincidentally matching numeric ID. If an earlier upgrade already emptied the assessment tables, recovery requires a pre-upgrade backup.

For the table-rebuild procedure and the checks before commit, see [SQLite schema changes](https://www.sqlite.org/lang_altertable.html#making_other_kinds_of_table_schema_changes) and [foreign key checks](https://www.sqlite.org/pragma.html#pragma_foreign_key_check).

### Check grades after a PDF is replaced

Compare the current PDF with the review before sending grades for an activity upgraded from an older release. An older installation could reuse a submission ID and its grade when a learner replaced a PDF. Timestamps alone cannot reliably separate those versions, especially within the same second. If there is any doubt, review the current PDF again and compare the result with the LMS gradebook.

After upgrading, a replacement gets a new submission ID. The group and individual grade destinations stay together. The new file starts ungraded. Teachers can consult the most recent prior review separately. A replacement does not keep an archive of earlier PDFs. Reopen a stale grading screen, review the new file and sync again. An existing grade in Moodle stays there until a new grade is sent. Check the gradebook after any interrupted or partially successful sync.

### What the converter stores

The converter writes the store of 13 December 2026, so run it only after the new backend has migrated the restored copy (step 3); it refuses a destination without `access_keys`, `conversations`, `activity_conversations` and `participant_aliases`. What was said goes to `conversations` under the activity’s key, an `access_keys` row of origin `activity` created in the same transaction, and names no person. The activity’s own index, `activity_conversations`, says whose conversation it is and keeps its title, archive flag and creation time. A conversation that used several assistants lists them in `conversation_assistants`. Its starting prompt goes to `conversation_prompts`, owned by the key. Attachments go to `attachment_blobs` and `conversation_attachments`, the receipt to `chat_imports`.

Only the line the student ended on is kept: the chain of messages that ends at the conversation’s current message, with the original message IDs. Alternative answers and abandoned edits are left out, and so is Open WebUI’s flat copy of the line beside the message graph. An attachment carried only by left-out messages is not stored. Every message and every attachment reference is still checked, so a malformed branch or a missing file on a left-out message still holds the conversation for review.

A conversation goes to the participant line that carries its Open WebUI account. The upgrade merges the two lines that a change of an activity’s privacy setting in the LMS gave some people, and keeps each line merged away as an alias. A conversation of such a line goes to the line it was merged into. An account found on more than one line, or on a line and among the aliases of another, is held as `ambiguous_participant`.

Conversations without a participant line often belong to teachers who tried their own assistants in Open WebUI: the account’s address is that of a Creator teacher. They are held as `teacher_chat`, counted apart from `unmapped_participant`. The addresses are compared without regard to upper and lower case, since the two stores did not always spell an address alike. An address that two Creator teachers share in that comparison names neither, and the conversation is held as `teacher_chat_ambiguous_address`. With `--teacher-chats-to-creator`, each goes to that teacher’s own Creator chats with its starting prompt, when its assistant belongs to the teacher’s organization, and is held as `teacher_chat_other_organization` otherwise. Creator chats keep one assistant and no attachments, so such conversations stay held as `teacher_chat_multiple_assistants` or `teacher_chat_attachments`. End-user accounts are learners, not teachers. The receipts go to `creator_chat_imports`, which the converter creates on its first such run. A rerun, with or without the flag, imports nothing twice, and does not restore a chat the teacher has deleted.

### The ledger

Use `--report NEW_FILE.jsonl` for the private reconciliation ledger. Each row gives the source ID, mapped native ID, activity (`creator_user_id` for a teacher’s chat), assistants, how the conversation was placed (`placement`: `account`, `alias`, `publication` or `creator`) and its counts, or the reason for review. The counts compare like with like. `source_messages` and `source_attachments` count the line the student ended on in the source. `destination_messages` and `destination_attachments` count what the destination holds, read back from the stored rows. `dropped_branch_messages` and `dropped_branch_attachments` count what was left out. The totals add these up as `message_nodes`, `attachment_references`, `dropped_branch_messages` and `dropped_branch_attachments`, count placements through an alias as `placed_through_alias`, and count a teacher’s chats as `teacher_chats_would_import`, `teacher_chats_imported` and `teacher_chats_already_imported`. The final completion record distinguishes a finished run from an interrupted one. Compare the counts before opening traffic.

The ledger appears under that name only after the run has completed and, with `--apply`, committed. The name must be unused: the converter checks this before it reads anything. A failed apply is rolled back as a whole and leaves no ledger. It leaves `NEW_FILE.jsonl.failed` instead, replacing any earlier one: `rolled_back` marks conversations that had been imported before the failure, `failed` marks the conversation being processed, and the final record has `completed` false. Nothing in that file is in the destination unless it reads `already_imported`. Correct the cause and retry with the same name. A `.partial` file beside it remains only when the process was killed outright, which makes it no ledger, or when the converter reports that it could not place the finished ledger under the given name.

## Switch and restore

At the final write cutoff, take a new paired snapshot and rehearse the same checks against it. Keep traffic closed while comparing permissions, including archived chats and both attribution settings. Direct the existing course URLs to the verified native installation. The deployment no longer starts Open WebUI.

To roll back, quiesce the native writer and snapshot native changes first. Restore the original snapshot into fresh directories, point the previous release at those directories and verify the last pre-cutoff conversation and its files before reopening. Messages written after cutover belong to the native store. Preserve and reconcile them separately before switching back. Restoring an old snapshot alone cannot carry those messages across.

### Password logins on installations predating native authentication

Historical chat-only accounts and their conversations stay in the database. Those accounts cannot sign in. Restoring a password or a historical grant does not restore access. Learners open chat through the LMS.

When an existing password user still depends on the historical credential store, verify the historical WebUI account and the corresponding native account against the institution’s records. Supply that reviewed mapping separately with `--password-map PATH`, using the same JSON object format as `--account-map`. Run the preview and reconcile the credential counts before applying it to the restored copy. Only a matching active source login and an enabled native password account with an empty password hash qualify. An existing native hash takes precedence. The receipt prevents a later rerun from restoring a password that an administrator has cleared. Keep the mapping and source file with the protected backup.
