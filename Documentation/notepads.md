# One exercise per conversation

A Notepad is an ordered set of pages written by a teacher. The assistant reads a whole page when a conversation starts. It keeps the original text for subsequent turns. You can use one page for the rules of a lab and a second one for a randomly chosen exercise.

## In Creator

1. Open **Sources of Knowledge / Notepads**, choose **New Notepad** and give it a name.
2. Enter a title and text for each page. Choose **Save Notepad**. Each title must be distinct. Braces and titles made entirely of digits are reserved for the marker syntax.
3. Edit an assistant, open **Advanced Mode** and choose **Add Notepad page** in the prompt filters. Select the book. Choose a position, title or random range.
4. Insert the marker, then move it in the system prompt if you need to. **Preview sample** shows the expanded prompt and the page that was drawn. Saving the assistant stores the markers and links. The real draw happens in the learner’s conversation.
5. In the activity dashboard the teacher sees the short name, page number, title and revision on each chat. A named activity shows the student. A confidential activity keeps the account identity hidden. The teacher can read the labels without expanding a transcript.

A student can start a new conversation and draw again. Two draws can also match. Use this for practice. A graded allocation that must stay tied to a student across all attempts needs a different rule.

## In the CLI or LEGATUS

The same commands work in the CLI and the LEGATUS command runner. LEGATUS asks for approval to create or change a Notepad in guided use. Its session notebook is separate.

```sh
lamb notepad create Physics --pages '[{"title":"Heat","text":"Compare heat transfer in two cups of water."}]' -o json
```

Read the returned ID and revision. Replace `BOOK_ID` below with that ID. A new Notepad starts at revision 1. Adding a page increases the revision.

```sh
lamb notepad list --search Physics
lamb notepad add-page BOOK_ID --revision 1 --title Light --text "Describe a ray of light through a prism."
lamb notepad get BOOK_ID
lamb notepad get BOOK_ID --page 2
lamb assistant create Practice --description "A short physics exercise" --notepad exercises=BOOK_ID --random-filter --system-prompt 'Offer this exercise and ask for a prediction. {{PAGE:exercises:{{RANDOM:1-2}}}}'
```

Use the returned assistant ID to run `lamb assistant preview-filters ASSISTANT_ID`. Review the page before publishing the assistant. For an existing assistant, read its full prompt first. Preserve its other instructions when editing it.

| Marker | What changes for a new conversation |
|---|---|
| `{{PAGE:exercises:1}}` | The page now in position 1 is selected. Reordering changes which page this is. |
| `{{PAGE:exercises:Heat}}` | The page follows its title through a reorder. Renaming it requires updating the marker. |
| `{{PAGE:exercises:{{RANDOM:1-2}}}}` | Random integers runs before the page filter. The inclusive range must fit the current pages. |

A short name such as `exercises` belongs to the prompt. It links to the stable ID of a Notepad. Two books with the same display name can have different short names. To link several books, use `--notepad exercises=BOOK_ID,rules=SECOND_ID`. Use the page filter once, as the last enabled filter. Text inside a page is inserted literally.

## Editing and sharing

- New conversations use the latest saved revision. Existing conversations retain the system prompt they started with, even after an edit or deletion. A stateless API client must preserve the returned prompt context for follow-ups. A stored conversation keeps it on the server.
- Coordinate changes to titles, order, sharing and deletion. Missing pages or lost access stop new conversations that require them. Removing access cannot recall text already sent to a model.
- A personal Notepad is private initially. Organization sharing gives all Creators and Teams in that organization read access. They can use the pages in their assistants. Within a Team, members can change the Team’s own pages. Only the owner can change sharing, subject to the existing organization and account permissions.
- Keep student notes, identifiers, private solutions and secrets out of these pages. They become model input and the model may repeat them. A page is teaching material, never a private record about a student.
- If another editor saved changes first, copy any work you want to keep, reopen the book, check the revised order and apply your changes to that revision.

## Deployment

Deploy the Notepad storage and filter routes before the clients. The database migration uses schema 55 on the private 0.9 branch. Back up the database before upgrading. No page text goes into the classroom page labels.

| Setting | Default | Allowed values |
|---|---|---|
| `LAMB_NOTEPAD_MAX_PAGES` | 100 | 1 to 1,000 |
| `LAMB_NOTEPAD_MAX_PAGE_TOKENS` | 2,000 | 1 to 100,000 |

The server checks new edits with the GPT-2 vocabulary in `tiktoken`. Actual token usage depends on the destination model. The packaged backend prepares the vocabulary at build time. For a disconnected installation running from source, prepare `tiktoken.get_encoding('gpt2')` in the service account’s cache before going offline. A document has a separate limit of 1,000,000 characters in page text. The expanded system prompt must fit within 100,000 characters for every possible draw.
