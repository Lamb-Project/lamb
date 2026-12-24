# Moodle approvals and ingestion settings

Implemented on `feature/moodle-connector-487`, engine 0.7.8 and AAC pack 1.9.0.

## Approval presentation

The Moodle connection page includes a personal **Advanced mode** setting beside the QR connection controls. Basic mode is the default. Basic mode shows the purpose, resource names, sources and relevant choices. It hides full prompts, processor names and command syntax. Advanced mode shows the full configuration and executable command. Published text and grade proposals remain visible in either mode. The setting applies to all the user's LAMB LEGATUS conversations, from the next approval message; it never grants additional permissions. It survives disconnects and applies across browsers.

For each pending action, the application asks the organization's **Small Fast Model** to explain the proposed change in one short sentence. This is the model configured under organization model settings, separate from the AAC driver and its translation utility model. OpenAI-compatible and Ollama configurations are supported. If absent, unsupported, unavailable or too slow, the deterministic review remains usable. There is no fallback to another provider. Configure the Small Fast Model if generated explanations are wanted.

The call receives bounded proposed action values, not the conversation or retrieved documents. It has no tools, cannot change the queued command and cannot authorize execution. Its explanation supplements the exact review. Import source, destination, excluded files, conversion warnings and chunking remain visible; grade proposals retain the submission and proposed values. Action details may reach a hosted small/fast provider, as disclosed on the Moodle page.

Explanations use the session's effective response language. They are cached with the pending action, including failures, so repeated approval discussions do not repeat the call. Changing the presentation setting does not rewrite prior conversation messages or the pinned system prompt. The auxiliary request has a 30-second overall limit. Provider errors never become approval errors.

Read-only Moodle commands are automatically authorized by the registered command contract. The AAC recipes explicitly tell the model to execute the reads needed for a user request without asking permission. Course and owner checks still apply. Unknown commands are refused. Importing into LAMB is a write even when Moodle access is read-only, so it retains one application confirmation.

A prepared action has **Create / Approve**, **Edit proposal**, and **Cancel** controls. Approval executes the exact reviewed action once, with no further yes/no question. Edit asks for your changes and prepares a new review without executing the old action. Typed yes/no is still supported. Reloading a conversation restores only its current pending approval. An old card from another tab cannot repeat an already handled action.

When requesting a new KB containing a Moodle folder, use the combined import below. Its one review covers both creation and the selected files:

```text
moodle import folder FOLDER_REF --new-kb "Teacher readings" --description "Sources for teachers" --chunk-size 2000 --chunk-overlap 100
```

Choose `--new-kb NAME` or `--to kb KB_ID`. The terminal CLI adds `lamb`, `--session SESSION_ID`, and then `--confirm REVIEW_ID` to execute the review. Status returns the created `destination.kb_id`. Partial imports retain the KB and completed files; continue the same batch using `moodle folder finish BATCH_ID`. If KB creation has an unknown outcome, the batch reports that and will not create another KB automatically. Inspect the KB list before starting another batch.

## Ingestion choices

Both LiteShell and `lamb moodle` accept these options on `import file`, `import page`, `import book`, `import folder`, `import course` and `import refresh`.

| Option | New import default | Meaning |
|---|---|---|
| `--chunk-size` | 1000 | 256 to 8192 characters or 128 to 4096 splitter tokens |
| `--chunk-overlap` | 100 | Zero to half the chunk size, in the same units |
| `--splitter-type` | `RecursiveCharacterTextSplitter` | Also supports `CharacterTextSplitter` and `TokenTextSplitter` |

The character splitters use characters. TokenTextSplitter uses its own tokenizer's tokens, not a measurement of the assistant model's context window. The defaults preserve the existing Moodle import behavior; they are not a claim that every ingestion plugin has the same defaults. Converter selection remains automatic according to the supported file type. These options do not enable arbitrary plugins or unsupported formats.

For example, in AAC LiteShell:

```text
moodle import folder FOLDER_REF --to kb KB_ID --chunk-size 2000 --chunk-overlap 200
moodle import refresh IMPORT_ID --chunk-size 3000
```

The terminal CLI uses `lamb moodle ...` and requires its owned `--session SESSION_ID`; the confirmation request also carries `--confirm REVIEW_ID` returned by the review endpoint.

The chosen settings are part of the exact approval, each file's receipt and the ingestion job. Folder settings apply to every included file. Changing options invalidates an existing approval. `finish` resumes the approved settings, without starting duplicate imports. Refresh reuses the original receipt's settings for omitted options, including a partial override such as changing only chunk size. Pre-option receipts retain the previous 1000/100 behavior. Single-file grounding keeps the full document and rejects chunking options.

The AAC must use an explicit user request rather than silently substitute defaults, and inspect job parameters before claiming what was applied. An ingestion job completing does not itself prove useful retrieval; query the KB for that.

## Preparing the import

A review checks ownership of an existing destination before downloading its files. The teacher approves a maximum amount of work. Confirmation checks the sources, destination, conversion and split again. Request a fresh review after a change or for an approval issued before workload checks. On refresh, earlier settings remain in force unless explicitly overridden. An old setting outside the current limits requires a valid override.

The review shows jobs, passages, converted bytes and total UTF-8 bytes after overlap. LAMB uses the actual selected splitter on converted text. The KB service checks the approved amounts before sending passages for embedding. A converter difference that produces more work stops that job. Verify the source and settings before trying again.

| Limit | Scope |
|---|---|
| 10 MiB | Original and converted text per document |
| 20 documents and 20 MiB | Folder, for both source and conversion |
| 30 documents and 30 MiB | Course selection, for both source and conversion |
| 10,000 passages and 40 MiB of text after splitting | Whole import, including all files |
| 100 selected entries | Folder path or course selection, including excluded files |
| 4,096 entries | Folder inventory scanned even for a narrow path, or course module inventory |

A smaller path can help when a folder exceeds the selection limit. Split a folder larger than the scan limit in Moodle. For excess passages, select fewer documents, increase chunk size or reduce overlap. An oversized paragraph with the paragraph-only splitter requires a larger size or recursive splitting. A provider can impose a smaller input limit.

The limits keep reviewed batch work comparable to rebuilding one large KB file. In a local test with 1,048,542 bytes of repeated bilingual paragraphs, recursive splitting produced 1,135 passages at 1000/100. At 256/128 it produced 7,943 and at 128/64 it produced 15,887. The latter setting is outside the character range. At 1000/100 GPT-2 splitting produced 353. In a multilingual sample of 1,048,539 bytes the same token settings produced 632. These are sample counts. The review measures each document directly.

Rebuild both the KB and LAMB images, deploying the KB first. Their builds cache the hash-verified GPT-2 vocabulary for offline splitting. For a native installation, install both updated requirements and run `python -c "import tiktoken; tiktoken.get_encoding('gpt2')"` in each service environment during setup with the same persistent `TIKTOKEN_CACHE_DIR` as the running service. The LAMB review process has a 30-second limit per document and uses a private temporary directory. Linux workers also limit memory, file size and CPU time.

## Continuing work after interruption

Keep the batch ID. Run `moodle folder status BATCH_ID` from AAC or `lamb moodle folder status BATCH_ID --session SESSION` from a fresh authenticated CLI document session. This works for approved folder and course batches under the same Creator, organization, Moodle site and Moodle account. A fresh teaching-role check is required. An unused approval remains tied to its original connection and session.

The existing `status` reports all files completed or partial. Use `outcome` to choose an action.

| Outcome | What to do |
|---|---|
| `completed` | No further action. |
| `running` | A KB job is pending. When it finishes, use the offered command to verify it. |
| `retryable` | Resolve the temporary problem and continue the remaining approved files. |
| `terminal_partial` | Some files completed. Review the reasons and start a fresh review for any corrected files only. |
| `failed` | No work remains on this approval. Check the refusal and prepare a corrected selection. |
| `reconciliation_needed` | The destination may have accepted a request. Inspect the KB and its job history before doing anything else. |

One approval covers the whole reviewed list even after you close the browser. Choose Stop or run `moodle folder stop BATCH_ID` to stop before the next file. You keep completed uploads. If the server restarts, sign in again and check the batch status. Use `moodle folder retry BATCH_ID` for eligible failures before upload. Check uncertain deliveries before taking any further action.

Only responses with `can_continue` set offer `moodle folder finish BATCH_ID`. A continuation rechecks ownership, reads pending files only and skips added or changed material. A changed proposal requires a fresh review. Check individual file results before choosing another selection.

### When the new knowledge base may already exist

If the reply to creation is lost, use `moodle folder reconcile BATCH_ID` in AAC or `lamb moodle folder reconcile BATCH_ID --session SESSION` in the CLI. This looks up a private request ID bound to the owner, collection and Chroma index. It can restore a missing local registration. It never creates a collection, sends a document or deletes content. If the receipt matches, inspect the recovered destination and continue the remaining approved documents.

The KB upgrade adds a private `moodle_creations` table on startup. It holds a request ID, the collection ID, its Chroma ID and the owner ID. Removing a collection removes its receipt. Old KBs without receipts cannot be matched by name alone. If creation was the only uncertain operation, no files were sent. Check the directory and use a fresh `--to kb ID` review for the verified destination.

### When an upload or replacement may have succeeded

Use `moodle import list` to find your import ID, then `moodle import status IMPORT_ID`. Only records in courses you still teach are shown. In the CLI, prefix each command with `lamb` and supply `--session SESSION`. A new session is fine for the same Creator and Moodle account.

For an uncertain KB transfer, use `moodle folder reconcile BATCH_ID` for the batch or `moodle import reconcile IMPORT_ID` for one file. LAMB checks up to 500 job records in the owned collection and verifies a single matching job again by ID. If the inventory is larger, incomplete or ambiguous, inspect the job list and use `moodle import reconcile IMPORT_ID --job-id JOB_ID`. The job must match the collection, import and attempt, including the reviewed content. Choosing a job ID alone cannot authorize an unrelated replacement.

Reconciliation sends no files and removes no content. When a replacement succeeds, verify the proposed destination and confirm `moodle import finish IMPORT_ID` to retire the previous file. A failed replacement retains the previous completed revision. If the evidence is missing or inconsistent, keep the files and resolve the discrepancy with the KB administrator before starting any fresh review. Never repeat an uncertain upload as a recovery step.

### When a direct single-file import is interrupted

Use `moodle import reconcile IMPORT_ID` without a job ID. A new upload has one private receipt with a unique file reference. LAMB checks the owner's exact reference, byte count and hash. On refresh it checks the original reference. A matching new file restores its citation and completes the receipt. An unchanged original after an interrupted refresh retains its last completed revision. A different or missing file requires inspection. LAMB will not overwrite a local edit during refresh.

New receipts keep source details and reviewed hashes. They omit the uploaded content and the original source bytes. Previously saved records stay in place. A direct upload from an older release without a recorded reference cannot be identified safely by its name alone.

## LAMB 1.0 follow-through

The library-based replacement must preserve user-selectable ingestion parameters across UI, CLI and AAC, with defaults only when omitted. Store effective plugin/chunking choices in library ingestion provenance; show them in approval and status; retain them on re-ingestion unless explicitly overridden. This is an acceptance requirement for the future library migration, not an implementation on the parked alpha branch.
