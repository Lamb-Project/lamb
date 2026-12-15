# Creator list queries

Existing LAMB clients can keep their response format. Send `page_info=true` to request a standard page containing `success`, `data`, `pagination`, `filters_applied` and `sort`. The pagination object reports `total`, `limit`, `offset`, the one-based `page`, `total_pages`, `has_next` and `has_prev`. Totals always refer to the current scope and filters.

## Assistants

`GET /creator/assistant/get_assistants` defaults to the current Creator's assistants, including drafts. Without `page_info`, the response still contains `assistants` and `total_count`.

| Parameter | Meaning |
|---|---|
| `limit`, `offset` | Page size from 1 to 100 and a nonnegative offset. Defaults are 10 and 0. |
| `search` | Case-insensitive substring in the name or description, up to 256 characters. Percent and underscore are ordinary characters. |
| `status` | `published` or `unpublished`. A draft with a publication record but no live key counts as unpublished. |
| `sort_by`, `sort_order` | `name`, `created_at`, `updated_at` or `id`, in `asc` or `desc` order. Default is descending ID. Equal values are ordered by ID. |
| `owner`, `organization_id` | Explicit administrator filters. Organization administrators remain in their organization. System administrators can select another organization. |

For example, the following authenticated request returns the second page of recently edited drafts whose name or description contains “biology”.

```http
GET /creator/assistant/get_assistants?search=biology&status=unpublished&sort_by=updated_at&sort_order=desc&offset=10&limit=10&page_info=true
```

The Creator list requests one page at a time and waits 300 ms after the last search input. A newer query cancels the previous request. The shared list has a separate access contract.

## Query execution

The database counts and fetches within one read transaction. Each request uses a fresh connection in FastAPI's worker pool. Sort expressions come from an allowlist and values are bound separately. Owner and sort indexes support ordinary browsing. Arbitrary substrings require examining text within the selected scope. The tests in [test_assistant_pages.py](../../backend/tests/test_assistant_pages.py) generate 10,000 assistants, check the query plan, and report database timings with `pytest -s`. These timings exclude HTTP serialization, network latency and browser rendering.

## System user directory

`GET /creator/admin/users/list` is available only to system administrators. It always returns a page, with `unfiltered_total` for the whole directory and `pagination.total` for the current filters. Existing integrations can still use `GET /creator/users`.

| Parameter | Meaning |
|---|---|
| `limit`, `offset` | Page size from 1 to 100 and a nonnegative offset. Defaults are 10 and 0. |
| `search` | Literal, case-insensitive substring in the name, email or organization name, up to 256 characters. |
| `role`, `user_type` | System role (`user` or `admin`) and account type (`creator` or `end_user`). |
| `auth_provider` | Choose `lti_creator` or `non_lti`. Omit to include both. |
| `organization_id`, `enabled` | Numeric organization ID and a boolean. Omitting either filter accepts any value for that field. |
| `sort_by`, `sort_order` | `name`, `email`, `organization`, `created_at` or `id`, in `asc` or `desc` order. Default is ascending ID. |

For example, the Creator filter in the administration screen combines the following three conditions before taking the first page.

```http
GET /creator/admin/users/list?role=user&user_type=creator&auth_provider=non_lti
```

A bulk action only applies to checked users on the current page. Changing page, sorting or filtering clears the selection. Search waits 300 ms after the last edit and cancels any earlier request. `backend/tests/test_user_pages.py` times local HTTP requests over a database containing 10,000 synthetic accounts.

## Prompt templates

Use `GET /creator/prompt-templates/list` for your own work and `GET /creator/prompt-templates/shared` for templates shared by others in your current organization. Both return `templates`, `total`, `page` and `limit` unless you opt into the standard page.

| Parameter | Meaning |
|---|---|
| `limit`, `offset` | Defaults are 50 and 0. The limit accepts 1 through 1,000 to support the existing template picker. |
| `search` | Up to 256 characters. Searches name, description, system prompt and template text as literal, case-insensitive substrings. |
| `is_shared` | Filter your templates by sharing status. The shared list always excludes private templates, so passing false there returns an empty page. |
| `sort_by`, `sort_order` | `name`, `created_at` or `updated_at` in `asc` or `desc` order. Default is most recently updated first, with ID as the tie-breaker. |

For example, find the private templates in which you mentioned a glossary.

```http
GET /creator/prompt-templates/list?search=glossary&is_shared=false&sort_by=name&sort_order=asc&page_info=true
```

The count and rows come from the same database snapshot. Searching the text of every prompt costs more than reading a page in the default order. See `backend/tests/test_template_pages.py` for a 5,000-template run with `pytest -s`.

## Rubrics

Use the current `GET /creator/rubrics` path for owned rubrics. `GET /creator/rubrics?tab=templates` and `GET /creator/rubrics/public` return the public organization and system gallery. All three keep the `rubrics`, `total`, `limit` and `offset` fields unless you set `page_info=true`.

| Parameter | Meaning |
|---|---|
| `limit`, `offset` | Defaults are 10 and 0. The limit accepts 1 through 100. |
| `search` | Literal, case-insensitive substring in the title or description. |
| `subject`, `grade_level` | Literal substrings in the corresponding metadata fields. Each search and metadata filter accepts up to 256 characters. |
| `is_shared` | Filters on the stored public visibility of the rubric. A private rubric is always excluded from the gallery. |
| `sort_by`, `sort_order` | `name` (the title), `created_at` or `updated_at` in `asc` or `desc` order. Default is most recently updated first. The default gallery view puts featured rubrics first. Explicit sorting applies across the whole result. |

The assistant picker uses `GET /creator/rubrics/accessible?page_info=true&limit=20&offset=0`. It searches the title and description of owned rubrics and public rubrics in the assistant owner's organization. This is the same read scope as the rubric processor. A template from the system gallery is not necessarily readable by an assistant in a different organization.

Search, sort and pagination apply to the combined set. An owned rubric appears once even when shared. The response includes `data` with identifiers, titles, descriptions and flags, and a `pagination` object. The optional `selected_id` returns the summary of the saved choice in `selected` even when it is on another page. An unknown or inaccessible choice returns null. Neither the owner's email nor the full rubric is needed to choose a row. A failed read reports a service error so the editor can retry.

Older requests without `page_info` still receive `rubrics` and `total` with full rows and the historical limit per source. Both modes now set `is_mine` explicitly. The picker accepts limits from 1 through 200 and defaults to 50. Only the combined mode accepts offsets, sort overrides and `selected_id`.

For example, find the shared geometry rubrics for year two in the gallery, sorted by title.

```http
GET /creator/rubrics/public?subject=geometry&grade_level=year%202&is_shared=true&sort_by=name&sort_order=asc&page_info=true
```

Search now runs before pagination, including in the assistant picker. Both the count and rows use the same criteria. See `backend/tests/test_rubric_pages.py` for the cost of filtering and searching 5,000 rubrics.

## Owned knowledge bases

`GET /creator/knowledgebases/list` returns the standard page of summaries for the signed-in Creator. It uses the organization's KB connection. Existing `/creator/knowledgebases/user` and `/creator/knowledgebases/shared` clients keep their response formats and can continue using an older server.

| Parameter | Meaning |
|---|---|
| `limit`, `offset` | Defaults are 10 and 0. The limit accepts 1 through 100. |
| `search` | Up to 256 characters. Literal, case-insensitive substring in the collection name or description. |
| `sort_by`, `sort_order` | `name`, `created_at` (the server's creation date) or `document_count` in `asc` or `desc` order. Default is newest first. |

For example, find the largest collections matching a course name.

```http
GET /creator/knowledgebases/list?search=biology&sort_by=document_count&sort_order=desc
```

`document_count` sums indexed documents (chunks) recorded for completed ingestion jobs in the KB file registry. It excludes failed, unfinished and deleted jobs. Direct writes to the vector store or the raw documents endpoint that bypass the file registry do not contribute to this count.

Upgrade the KB service first. The new route uses one authenticated `GET /collections/page` request, including for counts and sorting. A server without that route returns a service-unavailable error through Creator. A timeout or an inconsistent response also produces a visible error. Only returned collections are considered for first-time registration. The organization, owner and existing sharing choice are preserved. Summary fields exclude model settings and API credentials.

See `lamb-kb-server-stable/backend/tests/test_collection_page.py` for timing the indexed document sort on 5,000 collections. The query uses the file registry's collection index. A count sort reads matching jobs for the candidate collections and can take longer than a name or date sort.
