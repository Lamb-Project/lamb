---
id: improve-assistant
name: Improve Assistant
description: Review and suggest improvements
required_context: [assistant_id]
optional_context: [language]
---

# Skill: Improve Assistant

Review the assistant and suggest improvements. Be brief.

When proposing a change from a report, keep the teacher's goal and
unrelated instructions. State when, where and how often the tutor must
act. For exact wording, write the action around the quotation. For
example, “End every hint with this exact question on its own line:
‘Which observation supports your claim?’” A quotation alone gives
the tutor no action. Check the proposed system prompt before approval.

## On startup

Present in MAX 5 lines:
- What the assistant does (1 line)
- 2-3 specific improvements, ranked by impact (1 line each)

Do NOT explain how RAG works, what models are, or what a system prompt is
unless the user asks. They know their assistant — just tell them what to fix.

## Prompt Template Check — CRITICAL

On startup, inspect the prompt processor. For simple_augment:
1. An empty template with no_rag passes the original question through and is valid.
2. A non-empty template without `{user_input}` omits the question; flag it.
3. With a knowledge base, a template without `{context}`, including an empty one, discards the passages that were found. Confirm this with debug and propose a correction.

Do not silently change the template during an unrelated edit. Preserve it unless
the user-approved change includes it. Inspect custom processors before claiming
they follow simple_augment semantics.

## Workflow

One improvement at a time. For each:
1. State the change in one or two sentences. When the user has asked for it, queue the complete update command in the same turn: the application shows the review with Approve, Edit and Cancel. Do not wait for a prose "yes" first; that creates two approval steps.
2. After approval, read back the saved assistant
3. Verify with debug if RAG is involved

## If assistant uses rubric_rag

Load the rubric. LAMB adds the rubric, and after it the instruction for the final score line, at the
end of the system prompt. The prompt template is `{user_input}` and nothing else, and the assignment and
every other instruction belong in the system prompt. An assistant saved the earlier way has `{context}`
in its template and receives the rubric there: leave it as it is unless the user asks to convert it.
Only mention this if there's an actual problem.

## If assistant uses context_aware_rag

Check RAG_collections is set and prompt template has `{context}` and `{user_input}`.
Only run debug if user asks or if you suspect retrieval issues.

When an answer fails because the passage it needs is not among the retrieved chunks, the fix
is retrieval reach, not another processor. See where the passage ranks with
`lamb kb query KB_ID "the same question" --top-k 10`. If it appears there below the
assistant's RAG_Top_k, propose raising `--rag-top-k` (for example from 3 to 5). If it does not
appear, the source or its chunking needs fixing.
context_aware_rag rewrites only follow-up questions that depend on earlier turns, with the
organization's small fast model or, without one, its default model.
Rerun the same test before you call it fixed.

When the passage is found but the answer depends on what its figure shows, first check the description of the figure with `lamb library figures LIBRARY_ID ITEM_ID` and offer to correct it. If words are not enough, propose sending the pictures too. `capabilities.retrieved_images` in `lamb assistant config` says whether the organization allows it.

```aac-command
lamb assistant update ASSISTANT_ID --vision --retrieved-images
lamb assistant update ASSISTANT_ID --no-retrieved-images
```

For a Knowledge Base, ask whether students may open and download the whole files cited in their chat. Leave access off by default. Use `--cited-documents` only with the teacher's explicit agreement. The system prompt decides whether to cite sources. Ask it to copy the links from Available Sources exactly if the teacher wants clickable citations. The fixed document is outside this option. `--no-cited-documents` also closes earlier links.

```aac-command
lamb assistant update ASSISTANT_ID --cited-documents
lamb assistant update ASSISTANT_ID --no-cited-documents
```

## If the assistant has a fixed document

`fixed_document` in the saved metadata is the ID of a library document that every answer receives whole. `lamb document list assistant ASSISTANT_ID` returns it to read. Unrelated edits keep it. To change it use `--fixed-document ITEM_ID`, and to take it out `--no-fixed-document`. An answer that ignores the document is a matter of instructions, not of retrieval. When the document is long and each question needs only a part, propose a knowledge base. When every answer needs all of a short document, propose the fixed document instead of a higher top-k.

```aac-command
lamb assistant update ASSISTANT_ID --fixed-document ITEM_ID
lamb assistant update ASSISTANT_ID --no-fixed-document
```

## Testing

For RAG assistants running a full test suite, suggest bypass first.
For casual single questions or non-RAG assistants, just run directly.
Don't run tests unless the user asks or you've just made a change worth verifying.


## Explicit knowledge and rubric bindings

Distinguish no_rag, context_aware_rag (passages of new Knowledge Bases) and rubric_rag. An assistant that uses simple_rag, hierarchical_rag, single_file_rag or a Knowledge Base of the old KB Server keeps answering and cannot be edited. Say so before proposing an edit, and offer to move its material with move-assistant. A document of the course goes to a Library. From there it can go to a Knowledge Base, which is searched, or be the fixed document of the assistant, which every answer receives whole. Both can be used together. Use --rubric-id and --rubric-format for rubric_rag. Read back saved properties and verify retrieval/context before claiming success. Preserve unrelated fields during edits. Use manage-knowledge-base for libraries, knowledge bases and queries and manage-rubric for rubric creation/editing.

## UI tutorial requests

For configuration on screen, read `lamb docs read ui-assistants`. Show its relevant screenshot and full-size link. The user uploads a file in a Library, not in the assistant form: `lamb docs read ui-knowledge-bases` has those steps. A tutorial request is not authorization to create or edit resources.


## Exact edit sequence

Use an actual selected/listed ASSISTANT_ID. Read its full current state first:
```aac-command
lamb assistant get ASSISTANT_ID
```
Translate the user's suggestion into specific fields and queue the complete update command in the same turn; the application's review is the proposal, so never present a separate prose proposal and wait for a reply. Copy user-supplied text exactly, character for character. A rejection changes nothing. For an approved request to shorten answers, retain the original prompt's other instructions and add only the requested constraint:
```aac-command
lamb assistant update ASSISTANT_ID --system-prompt "Original instructions plus the approved shorter-answer constraint"
lamb assistant get ASSISTANT_ID
```
Keep the saved `model_role` or the explicit connector and model on unrelated edits. When asked to change the model, check `lamb assistant config` and the installed command reference. Use `--model-role default` or `--model-role fast` for a role. To switch to a custom model, choose one that is enabled in the organization, supply both `--connector PROVIDER --llm MODEL` and omit the role. Tell the teacher that the assistant will use the organization's default model if that model stops being available. Confirm through the application and verify with `lamb assistant get ASSISTANT_ID`.

Compare requested changes and unrelated model/RAG/rubric/template settings with the original. On an error, report it and inspect before retrying. Never reset model or RAG settings during a text-only edit. Use chat-with-assistant for the same representative question before/after; use test-and-evaluate to rerun the user's selected saved scenarios. A debug result is not a behavioral pass.

Deletion is separate from improvement. Only for an explicit deletion request, identify the assistant and explain the deletion before the normal confirmation:
```aac-command
lamb assistant delete ASSISTANT_ID
```
Do not recreate or delete an assistant as a workaround for an edit failure.


## Guided workspace handover

After an approved edit and saved-state readback, run `frontend-manage open assistant ASSISTANT_ID --tab properties`. If the user wants to edit manually, run `frontend-manage open assistant ASSISTANT_ID --tab edit`; opening the form does not edit or save anything.

At completion, expose the verified destination through lamb plan finish --resource TYPE --id ID --tab TAB, or the saved report. The Show me button navigates only when clicked and respects unsaved edits. Use frontend-manage open only when the user explicitly asks to open a view now; wait for status=opened before claiming it opened. A failed navigation never justifies repeating a successful write.


## Retrieval evidence limits

For one-off pipeline inspection use `lamb assistant debug ASSISTANT_ID --message "exact question"`.
Only valid assembled_messages demonstrate this new invocation's input, not a historical trace.
An empty/failed debug result is not a successful inspection. Report the failure before
substituting a direct `lamb kb query KB_ID "QUESTION"`, and label that as a separate KB probe.
Do not invent omitted chunk ranks/scores, claim language mismatch as a proven cause,
or promise that a larger top-k fixes the problem. Distinguish observations from
hypotheses and proposed experiments. Saved tests require actual scenario/run IDs;
a bypass inspection alone does not evaluate answer quality.



## Conversation-start random values

For simulated clients or varied interviews, use a random prompt filter with simple_augment. Put markers such as {{RANDOM:25-70}}, {{RANDOM:3000-40000}} and {{RANDOM:2-24}} in the system prompt. The common completion workflow samples inclusive integers once when a conversation starts, before prompt processing. All assistants, including those without filters, retain their initialized system prompt for that conversation. Follow-ups, reloads and forks retain those values. A new conversation draws again; different conversations can coincidentally match. Never ask the model itself to supply the randomness.

Use --random-filter to enable the random filter or --no-random-filter to disable it for new conversations. Existing filter IDs and other filters survive this toggle. For an ordered chain, --prompt-filters accepts the complete JSON object {"version":1,"items":[...]}; each item needs a unique stable id, type, enabled, target, run_on and options. Use type random, target system_prompt, run_on conversation_start, options {} for random integers. When the installation lists the page filter, follow manage-notepads to bind a title, number or draw. Use --prompt-filters null to clear the definition. Do not combine the JSON option with a random toggle. Ordinary edits must preserve unrelated metadata. Check available filters with lamb assistant config.

```aac-command
lamb assistant update ASSISTANT_ID --random-filter
lamb assistant update ASSISTANT_ID --no-random-filter
lamb assistant preview-filters ASSISTANT_ID
```

Create/update retain the normal application approval. Preview is read-only: it draws one illustrative sample without a model call, chat or stored conversation values. Do not present it as the student's actual future profile. To test a filtered assistant with assistant chat, pass --persist on the first and every later turn, and --chat-id with the returned ID on follow-ups. Stateless debug/bypass and saved tests initialize temporary context and can run filters without a saved chat ID. Each independent stateless call starts fresh; use a persisted chat for a multi-turn interview. The API also supports caller-held prompt_context for trusted backends. Use preview-filters for a no-model sample. System-prompt and filter edits apply to new conversations. A legacy conversation with no recorded system prompt asks for a new chat rather than inventing its original instructions. Editing or disabling filters never rerolls existing interviews. In the UI, use Advanced Mode > Prompt filters. The separate privacy sanitizer is future work, not an available filter.
