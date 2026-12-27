# The Library

LAMB's document repository. It **imports** documents into a structured markdown format with permalinks. Knowledge Bases **ingest** that content later (chunks, embeddings, vectors). Keep the two words apart.

It runs inside LAMB. Before 1.0 it was a separate container called Library Manager. The code, the SQLite file and the folder layout are the same, so an upgraded installation keeps its libraries where they were.

## Who does what

| Part | Work |
|---|---|
| `creator_interface/library_router.py` | Routes under `/creator/libraries`. Checks access, limits and the organization's plugin policy |
| `creator_interface/library_service.py` | Calls the Library outside the event loop. Answers 503 when its storage is unavailable |
| `operations.py` | What the Library can do. It trusts its caller |
| `runtime.py` | Starts and stops the import queue with LAMB. One LAMB worker owns it and another takes over if it ends |
| `tasks/` | The queue, and the short-lived process that converts one document |
| `plugins/` | One converter per kind of source |
| `services/` | Database records, stored files, uploads and cleanup |
| `provider_keys.py` | Reads the keys a plugin needs from the organization |

If the Library cannot start, LAMB runs without it and its routes answer 503.

## How an import works

1. The upload is saved, the job is recorded and the request returns with `status: "processing"`. Jobs survive a restart.
2. The queue starts a fresh Python process with an empty private folder. It has a time limit.
3. When LAMB runs as root, as in its image, the process changes to user ID 64001 before opening the document. That user cannot read LAMB's data or the Library. It receives no environment secrets, only the keys declared by its plugin.
4. LAMB accepts plain files from that folder, stores the original itself and publishes the item in one step.

The process keeps a broken document away from LAMB. It has network access, and conversions running at the same time share the same user, so it is not a complete sandbox. Without root there is no change of user.

A timeout stops the whole process group and marks the item as failed, with `processing_stats.timed_out`. Run the container with an init process (`init: true` in the Compose file).

### The same file again

A file already in the Library, with the same type and import settings, returns its item with `already_present: true`. No copy is stored and no conversion runs. If that import failed, the new upload tries it again under the same item. A changed file is a different document. Two Libraries never share an item.

## Import plugins

| Plugin | Sources |
|---|---|
| `simple_import` | Text, markdown and HTML, read directly. Subtitles (`.srt`, `.vtt`), written as a transcript with times |
| `markitdown_import` | PDF, Word, PowerPoint, Excel and more, converted to markdown |
| `markitdown_plus_import` | The same, plus optional descriptions of the figures in a PDF from a vision model |
| `url_import` | Web pages, through Firecrawl |
| `youtube_transcript_import` | YouTube transcripts |

A teacher can correct the title of an item and the description of each figure (`PUT /creator/libraries/{library}/items/{item}`). Descriptions go to `corrections.json` in the folder of the item. The converted text stays as it was, `content_service` applies them on every read, and an exported Library carries both. An empty description leaves the figure out of what an assistant reads. The Knowledge Bases with the document prepare it again, and its earlier passages answer until then.

Audio is not an import format. MarkItDown would send recordings to a public web service that nobody configured.

### PDF

Creator has one way to import a PDF. Teachers never choose a converter. `plugins/pdf.py` reads it, for both document plugins, and calls no model.

- **Pages.** One file per physical page, blank pages included, so `page_012.md` is page 12 of the PDF. `full.md` holds the same text without page marks.
- **Headings** come from the outline of the PDF. Without an outline a title is only a separate paragraph.
- **Tables** become markdown tables when the page draws a grid, or at least three horizontal rules. A table that would cut or lose a word stays as text. A table with fewer rules also stays as text.
- **Headers and footers** that repeat on more than a third of the pages, and on at least four, are kept only where they first appear. They have to say exactly the same in the same place. The only exception is a counter of the pages, such as "8 / 124", whose number follows them. Texts such as "Answer: 12" and "Answer: 27" all stay. Only the top and bottom margins are looked at, and a heading of the outline always stays.
- **Figures** are stored once each and linked where they appear. The caption in the document describes them. A picture repeated on most pages, such as a logo, is left out. Charts drawn with lines instead of a picture are not stored. A transparent background becomes white, as on the page.
- **Pages without text**, such as scans, are listed in `pages_without_text` of the metadata.

A PDF with a password, without any text or damaged fails with `processing_stats.problem` set to `password`, `no_text` or `damaged`. Creator explains it to the teacher. A plugin reports such a case with `SourceProblem`.

PDFs imported before this version keep the plain text they had. Delete the item and import the file again to get its pages and figures.

To add a plugin, register an importable class in a module of `plugins/`. Keep its constructor cheap. Declare the keys it needs in `required_keys`. Return JSON-compatible metadata, write scratch files only in the folder it receives, wait for its own subprocesses and set short network timeouts. It can be stopped at any moment.

## Summaries

`summaries.py` keeps a few lines that say what each document is about. An assistant reads them once per document, before the first passage of it that a search found. They are not part of the embeddings, so a new summary changes no Knowledge Base.

LAMB writes one after an import only if an organization administrator allowed it (`setups.default.library.document_summaries`, off by default). The text goes to the fast model of the organization and to no other. A document longer than 200,000 characters is read in parts. Pictures are never sent. The row in `document_summaries` is also the job. If it fails, the document works as before and the teacher can ask again (`POST .../items/{item}/summary`) or write the summary (`PUT .../items/{item}`). `request_id` tells a late answer from the one that is wanted. A corrected figure retires a summary written by a model (`problem: outdated`).

## Descriptions of the figures

An assistant does not see a figure. It reads the text between the brackets of its Markdown picture: the caption of the import, or what a teacher wrote in `corrections.json`.

`figure_descriptions.py` asks a model for a better one. An organization administrator chooses that model (`setups.default.library.figure_descriptions`, none by default), and LAMB tries it with a drawn number first, because some models ignore a picture without an error. `POST .../items/{item}/figures/{name}/description` sends one figure, its caption and about 3,000 characters around it, and returns a suggestion. Nothing is saved until the teacher saves it with `PUT .../items/{item}`. An import never sends a figure.

`model.py` makes the requests of both. When a person asks, the body names the model shown to that person (`provider`, `model`). If the organization uses another one by then, nothing is sent and the answer is 409 with `recipient_changed`.

## Stored format

```
content/{organization}/{library}/{item}/
├── metadata.json       # title, source, permalinks, plugin
├── source_ref.json     # where it came from
├── original/           # the uploaded document, unchanged
└── content/
    ├── full.md
    ├── pages/page_001.md
    └── images/img_001.png
```

Permalinks have the form `/docs/{organization}/{library}/{item}/content/full.md`. LAMB checks access on every request.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `LAMB_LIBRARY_PATH` | `library` under `LAMB_DB_PATH` | Database and content. The Compose file uses `/data/library` |
| `LAMB_LIBRARY_CONCURRENT_IMPORTS` | `3` | Conversions at the same time |
| `LAMB_LIBRARY_IMPORT_TIMEOUT_SECONDS` | `600` | Time limit of one conversion |
| `LAMB_LIBRARY_IMPORT_ATTEMPTS` | `3` | Attempts for a job interrupted by a restart |
| `LAMB_LIBRARY_MAX_UPLOAD_BYTES` | 500 MiB | Largest upload |
| `LAMB_LIBRARY_MAX_ZIP_BYTES` | 200 MiB | Largest library archive |
| `LAMB_LIBRARY_IMPORTS_PER_USER_MINUTE` | `10` | Import requests per Creator in a rolling minute |
| `LAMB_LIBRARY_IMPORTS_PER_ORG_HOUR` | `100` | Import requests per organization in a rolling hour |
| `PLUGIN_<NAME>` | `ADVANCED` | `DISABLE`, `SIMPLIFIED` or `ADVANCED` for one plugin |

The Compose file keeps the operator names `LIBRARY_MANAGER_MAX_CONCURRENT_IMPORTS` and `LIBRARY_MANAGER_IMPORT_TIMEOUT`.

File, URL, YouTube and ZIP imports share the two request limits. LAMB checks access to the library before counting. A refused request gets HTTP 429 with `Retry-After` and is not counted. System administrators are exempt.

## Database

SQLite in WAL mode. Alembic upgrades it when LAMB starts. Startup also adopts databases from before Alembic, after checking their tables. If the layout is unknown or references are broken, the Library stays off and the log says why. Work on a copy, and never force a stamp. Back up the database and the content together.

To develop a revision, use an empty scratch folder and run from `backend/`:

```sh
export LAMB_LIBRARY_PATH="$(mktemp -d)"
python -m alembic -c lamb/library/alembic.ini upgrade head
python -m alembic -c lamb/library/alembic.ini revision --autogenerate -m "Describe the change"
python -m alembic -c lamb/library/alembic.ini check
```

## Deleting

Deleting removes the records and queues the files for removal in the same transaction. Access ends at once. A small item normally finishes in the request (HTTP 200). A library, a large item or a delayed removal answers 202 with a `cleanup_id`. The queue retries disk errors and continues after a restart. A library ID cannot be reused until its files are gone.

At startup the log names folders without a record. Check the mounted volume and the backups before removing one.
