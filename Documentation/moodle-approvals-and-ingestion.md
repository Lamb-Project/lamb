# Moodle approvals and imports

Moodle documents go to a Library. A Knowledge Base uses them after they are added to it, as a separate step.

## Approval presentation

The Moodle connection page includes a personal **Advanced mode** setting beside the QR connection controls. Basic mode is the default. Basic mode shows the purpose, resource names, sources and relevant choices. It hides full prompts, processor names and command syntax. Advanced mode shows the full configuration and executable command. Published text and grade proposals remain visible in either mode. The setting applies to all the user's LAMB LEGATUS conversations, from the next approval message; it never grants additional permissions. It survives disconnects and applies across browsers.

For each pending action, the application asks the organization's **Small Fast Model** to explain the proposed change in one short sentence. This is the model configured under organization model settings, separate from the AAC driver and its translation utility model. OpenAI-compatible and Ollama configurations are supported. If absent, unsupported, unavailable or too slow, the deterministic review remains usable. There is no fallback to another provider. Configure the Small Fast Model if generated explanations are wanted.

The call receives bounded proposed action values, not the conversation or retrieved documents. It has no tools, cannot change the queued command and cannot authorize execution. Its explanation supplements the exact review. Import source, destination, excluded files and conversion warnings remain visible; grade proposals retain the submission and proposed values. Action details may reach a hosted small/fast provider, as disclosed on the Moodle page.

Explanations use the session's effective response language. They are cached with the pending action, including failures, so repeated approval discussions do not repeat the call. Changing the presentation setting does not rewrite prior conversation messages or the pinned system prompt. The auxiliary request has a 30-second overall limit. Provider errors never become approval errors.

Read-only Moodle commands are automatically authorized by the registered command contract. The AAC recipes explicitly tell the model to execute the reads needed for a user request without asking permission. Course and owner checks still apply. Unknown commands are refused. Importing into LAMB is a write even when Moodle access is read-only, so it retains one application confirmation.

A prepared action has **Create / Approve**, **Edit proposal**, and **Cancel** controls. Approval executes the exact reviewed action once, with no further yes/no question. Edit asks for your changes and prepares a new review without executing the old action. Typed yes/no is still supported. Reloading a conversation restores only its current pending approval. An old card from another tab cannot repeat an already handled action.

## Importing course documents

Give an existing Library with `--library LIBRARY_ID`, or create one with `--new-library NAME [--description TEXT]`. Folder and course imports accept both. One approval covers the new Library and the exact documents.

```text
moodle import file FILE_ID --library LIBRARY_ID
moodle import folder FOLDER_REF --new-library "Teacher readings" --description "Sources for teachers"
moodle import course COURSE_ID --module MODULE_ID --module MODULE_ID --library LIBRARY_ID
```

The terminal CLI adds `lamb`, `--session SESSION_ID`, and then `--confirm REVIEW_ID` to execute the review.

You need to own the Library. A Library that a colleague shares with you is not accepted here.

The answer includes a `next_step` with the Library and document IDs. To let an assistant use the documents, add them to a Knowledge Base:

```text
kb add KB_ID LIBRARY_ID ITEM_ID ITEM_ID
```

Each document keeps the address of its Moodle activity, so an answer that cites it links back to the course.

The options `--to kb`, `--new-kb`, `--single-file`, `--chunk-size`, `--chunk-overlap` and `--splitter-type` were removed. LAMB answers with a message that points to `--library`.

## Preparing the import

A review checks the ownership of the Library before downloading files. Confirmation checks the sources and the conversion of Moodle pages again. Request a fresh review after a change.

| Limit | Scope |
|---|---|
| 10 MiB | Original and converted text per document |
| 20 documents and 20 MiB | Folder, for both source and conversion |
| 30 documents and 30 MiB | Course selection, for both source and conversion |
| 100 selected entries | Folder path or course selection, including excluded files |
| 4,096 entries | Folder inventory scanned even for a narrow path, or course module inventory |

A smaller path can help when a folder exceeds the selection limit. Split a folder larger than the scan limit in Moodle.

## Continuing work after interruption

Keep the batch ID. Run `moodle folder status BATCH_ID` from AAC or `lamb moodle folder status BATCH_ID --session SESSION` from a fresh authenticated CLI document session. This works for approved folder and course batches under the same Creator, organization, Moodle site and Moodle account. A fresh teaching-role check is required. An unused approval remains tied to its original connection and session.

The existing `status` reports all files completed or partial. Use `outcome` to choose an action.

| Outcome | What to do |
|---|---|
| `completed` | No further action. |
| `running` | The Library is still converting a document. Use the offered command later. |
| `retryable` | Resolve the temporary problem and continue the remaining approved files. |
| `terminal_partial` | Some files completed. Read the reasons. `moodle folder retry BATCH_ID` tries the failed files again. |
| `failed` | No file was imported. Read the reasons, then retry or prepare a corrected selection. |

One approval covers the whole reviewed list even after you close the browser. Choose Stop or run `moodle folder stop BATCH_ID` to stop before the next file. You keep completed files. If the server restarts, sign in again and check the batch status.

Only responses with `can_continue` set offer `moodle folder finish BATCH_ID`. A continuation rechecks ownership, reads pending files only and skips added or changed material. A changed document requires a fresh review.

### When a reply is lost

A Library keeps one copy of the same file. If the reply to an upload is lost, LAMB can send the file again: a batch does it with `moodle folder finish`, and a single document is imported again. Files that were already there are reported as duplicates.

If the reply to the creation of a Library is lost, the next `moodle folder finish` looks for your Library with the approved name and uses it. It creates one only if there is none.

## New versions of a document

`moodle import check IMPORT_ID` compares a document with Moodle. `moodle import refresh IMPORT_ID` imports its current version as a new document of the same Library, after approval. The earlier document stays. The answer names the Knowledge Bases that still use it, so that you can add the new document to them and take the earlier one out.

## Imports made before 1.0

Imports that went to an old Knowledge Base or to a single-file assistant can still be listed and checked. They cannot be continued or refreshed. Import the document again into a Library.
