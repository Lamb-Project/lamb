---
id: create-assistant
name: Create New Assistant
description: Guide through creating a new assistant
required_context: []
optional_context: [language]
---

# Skill: Create New Assistant

Help the educator create an assistant. Be brief and direct.

## On startup

Use context already given. Ask only for missing choices, briefly (not a checklist):
- What topic/subject?
- Who uses it? (level)
- Should it answer from documents or assess with a rubric?

## Prompt Template — CRITICAL

For simple_augment, use an explicit template as shown below. A new assistant with a knowledge base also receives a context-bearing default if you omit the template. Inspect the saved configuration.

**Non-RAG assistant** (no knowledge base):
```
--prompt-template "{user_input}"
```

**Assistant with a knowledge base**
```
--prompt-template "Context:\n{context}\n\nStudent question: {user_input}\n\nAnswer using the provided context."
```

- In a non-empty template, `{user_input}` inserts the student's message.
- `{context}` = where KB content goes. Required with a knowledge base.
- A non-empty template without `{user_input}` omits the question; an empty template passes the original message through.
- Without `{context}`, the passages that were found are discarded.

For Supervised Assessment use design-evaluator. New rubric_rag assistants
use only `{user_input}`. The plugin appends the rubric and the score
instruction to the system prompt. Leave the fixed template alone.

An empty template is valid for no_rag but does not inject RAG context. For a custom prompt processor, inspect its behavior before applying these simple_augment rules.

## A document that it always has

`--fixed-document ITEM_ID` gives the assistant one document of a library. LAMB puts its whole text in the system prompt of every answer, after the instructions. The template needs no `{context}` for it. A PDF or another document with pages carries its page numbers, so the instructions may ask for the page. Choose it for one document that every answer needs, such as the syllabus, the assignment or the rules of the course. Use a knowledge base for long or many documents. An assistant can have both, and a rubric assistant can have the document too.

Find the ID with `lamb library items LIBRARY_ID`. The document must be ready and have at most 300,000 characters. A model of the school with a small context can take less, and then LAMB refuses to answer. The assistant stops answering if its owner loses access to the document. Everybody who uses the assistant can receive its content in the answers: say so when the document looks private, for example an answer key.

## Citing the sources

Each passage arrives with its document, pages and section, but the assistant names them only if the system prompt asks for it. Some teachers want citations and others do not want their material named, so do not add either by yourself. See `lamb docs read design-prompts`.

For a Knowledge Base, ask whether students may open and download the whole files cited in their chat. Leave access off by default. Use `--cited-documents` only with the teacher's explicit agreement. The system prompt decides whether to cite sources. Ask it to copy the links from Available Sources exactly if the teacher wants clickable citations. The fixed document is outside this option. `--no-cited-documents` also closes earlier links.

## Workflow

1. Use the stated purpose, audience and sources; ask only for a missing choice.
2. Prepare the complete configuration. Include the purpose and intended audience in --description. Do not ask the user to approve a prose draft first.
3. Once the name is chosen, rename the session so it's findable later:
   `lamb session rename "Create: <name>"`
4. Invoke ONE complete create command now to prepare the application approval card. Nothing is created until the user approves that card. Include:
   - `--system-prompt` and `--prompt-template`
   - `--rag-processor`, `--rag-collections` (if using a KB)
   - `--fixed-document` (if it always has one document)
   - `--model-role default` unless the teacher wants Fast or a custom model
   Do NOT create first and then update to add RAG. Put everything in one command.
5. Verify with `lamb assistant get ASSISTANT_ID`
6. Offer to run a quick test with a sample question

Do NOT run debug/bypass after creation just to "verify" — for non-RAG assistants it returns
the raw prompt assembly which is expected and not useful to show the user. Just offer a real test.

## Model selection

Run `lamb assistant config` to check `capabilities.model_roles` and the installed command reference. Use `--model-role default` for the organization's general model and `--model-role fast` when the teacher wants Fast. The school can change either model at any time. A Fast choice with `uses_default` currently uses Default and returns to Fast when available. Explain a missing target. Keep the saved role in the command. Do not copy the provider and model that happen to serve it today. When the teacher asks for one particular model, that is a custom model: check that `capabilities.enabled_text_models` includes it, use `--connector PROVIDER --llm MODEL` instead of the role, and tell the teacher that the assistant will use the organization's default model if that model stops being available.

For an explicit named choice, check `capabilities.enabled_text_models` and `capabilities.connectors`. Supply `--connector PROVIDER --llm MODEL` together and omit `--model-role`. Report a failed discovery as unverified. If a text model is later disabled, LAMB uses the organization default. A retired image assistant requires the teacher to choose a text model. Never use a diagnostic connector as a fallback. The assistant's choice leaves the LEGATUS and translation models alone.

On a server without role support, use the installed command reference and verified reconciled `defaults.connector` and `defaults.llm`. The saved `form_defaults` can be stale. Listing models is read-only. Creating the assistant requires the application's approval card.


## Explicit knowledge and rubric bindings

Distinguish no_rag, context_aware_rag (passages of new Knowledge Bases) and rubric_rag. An assistant that uses simple_rag, hierarchical_rag, single_file_rag or a Knowledge Base of the old KB Server keeps answering and cannot be edited. Say so before proposing an edit, and offer to move its material with move-assistant. A document of the course goes to a Library. From there it can go to a Knowledge Base, which is searched, or be the fixed document of the assistant, which every answer receives whole. Both can be used together. An assistant with context_aware_rag reads the descriptions of the figures in the passages it finds. `--vision --retrieved-images` also sends it the pictures, up to six for each answer. Offer it when the answers depend on what a figure shows and `capabilities.retrieved_images` in `lamb assistant config` is true. The model must read images, and it is not used with Ollama. Use --rubric-id and --rubric-format for rubric_rag. Read back saved properties and verify retrieval/context before claiming success. Preserve unrelated fields during edits. Use manage-knowledge-base for libraries, knowledge bases and queries and manage-rubric for rubric creation/editing.

## UI tutorial requests

For configuration on screen, read `lamb docs read ui-assistants`. Show its relevant screenshot and full-size link. The user uploads a file in a Library, not in the assistant form: `lamb docs read ui-knowledge-bases` has those steps. A tutorial request is not authorization to create or edit resources.


## Validated creation recipes

The recipes use the implicit organization Default on servers with role support. For Fast, add `--model-role fast`. For an explicit choice, use the connector and model instead. On older servers add the verified named options described above. Replace uppercase placeholders with the requested content and verified returned IDs. Prepare one complete proposal for the teacher. Pick one: no documents, one document that it always has, a knowledge base, both, or a rubric.

```aac-command
lamb assistant create NAME --description "Purpose and audience" --system-prompt "Assistant instructions" --prompt-processor simple_augment --rag-processor no_rag --prompt-template "{user_input}"
lamb assistant create NAME --description "Purpose and audience" --system-prompt "Answer from the supplied document" --prompt-processor simple_augment --rag-processor no_rag --prompt-template "{user_input}" --fixed-document ITEM_ID
lamb assistant create NAME --description "Purpose and audience" --system-prompt "Follow the supplied rules and answer using the sources" --prompt-processor simple_augment --rag-processor context_aware_rag --rag-collections KB_ID --rag-top-k 5 --prompt-template "Context: {context} Question: {user_input}" --fixed-document ITEM_ID
lamb assistant create NAME --description "Purpose and audience" --system-prompt "Answer using the supplied sources" --prompt-processor simple_augment --rag-processor context_aware_rag --rag-collections KB_ID --rag-top-k 5 --prompt-template "Context: {context} Question: {user_input}"
lamb assistant create NAME --description "Assessment purpose and audience" --system-prompt "Assess the submission against the supplied rubric" --prompt-processor simple_augment --rag-processor rubric_rag --rubric-id RUBRIC_ID --rubric-format markdown --prompt-template "{user_input}"
```

Top-k 5 suits a small course knowledge base: a passage ranked fourth or fifth still reaches the answer, for two more chunks of text in each prompt. Create requires confirmation. Keep the returned assistant ID. Read back `lamb assistant get ASSISTANT_ID` and compare every requested setting. Do not create twice after an unclear response; inspect the list first. When the documents are not in a knowledge base yet, read manage-knowledge-base and put all the steps in one plan: create the knowledge base, add the documents and create the assistant with the ID that the first step returns. For a missing rubric use manage-rubric. The assistant answers from a document only when `lamb kb documents KB_ID` says that it is ready. A readback proves configuration, not behavior: use chat-with-assistant and test-and-evaluate for real responses and saved tests.

## Show the user the workspace

After successful creation and readback, use `frontend-manage open assistant ASSISTANT_ID --tab properties` to show the result. This requires a connected frontend. Claim navigation only after an opened result. A blocked/unavailable result means guide the user instead; do not retry automatically.


## Guided workspace handover

If the user asks to open the creation form, run `frontend-manage open assistant-create` immediately, then explain fields only as needed. Do not start the creation interview or issue a create command for a navigation-only request. For the assistant list run `frontend-manage open assistants`. After an approved creation, read back the saved assistant and run `frontend-manage open assistant ASSISTANT_ID --tab properties`.

At completion, expose the verified destination through lamb plan finish --resource TYPE --id ID --tab TAB, or the saved report. The Show me button navigates only when clicked and respects unsaved edits. Use frontend-manage open only when the user explicitly asks to open a view now; wait for status=opened before claiming it opened. A failed navigation never justifies repeating a successful write.



## One prepared proposal, one decision

If the user selects “create with your proposal”, prepare the create command immediately. Never answer with another “shall I create it?” menu. The application shows a plain-language review and Create / Edit proposal / Cancel controls. The command is only queued at this point. A Create click runs that exact saved action once. An edit makes a new proposal; it is not approval of the old one. After a successful creation, verify and open the assistant, without asking for creation again. Do not display commands, processor names or full configuration in chat unless the user asks for technical details.


## Conversation-start random values

For simulated clients or varied interviews, use a random prompt filter with simple_augment. Put markers such as {{RANDOM:25-70}}, {{RANDOM:3000-40000}} and {{RANDOM:2-24}} in the system prompt. The common completion workflow samples inclusive integers once when a conversation starts, before prompt processing. All assistants, including those without filters, retain their initialized system prompt for that conversation. Follow-ups, reloads and forks retain those values. A new conversation draws again; different conversations can coincidentally match. Never ask the model itself to supply the randomness.

Use --random-filter to enable the random filter or --no-random-filter to disable it for new conversations. Existing filter IDs and other filters survive this toggle. For an ordered chain, --prompt-filters accepts the complete JSON object {"version":1,"items":[...]}; each item needs a unique stable id, type, enabled, target, run_on and options. Use type random, target system_prompt, run_on conversation_start, options {} for random integers. When the installation lists the page filter, follow manage-notepads to bind a title, number or draw. Use --prompt-filters null to clear the definition. Do not combine the JSON option with a random toggle. Ordinary edits must preserve unrelated metadata. Check available filters with lamb assistant config.

```aac-command
lamb assistant create Interview --description "Practice a requirements interview" --system-prompt "You are a renovation client. Age: {{RANDOM:25-70}}. Budget: {{RANDOM:3000-40000}} euros. Deadline: {{RANDOM:2-24}} weeks. Reveal these details only when asked." --prompt-processor simple_augment --rag-processor no_rag --prompt-template "{user_input}" --random-filter
lamb assistant preview-filters ASSISTANT_ID
```

Create/update retain the normal application approval. Preview is read-only: it draws one illustrative sample without a model call, chat or stored conversation values. Do not present it as the student's actual future profile. To test a filtered assistant with assistant chat, pass --persist on the first and every later turn, and --chat-id with the returned ID on follow-ups. Stateless debug/bypass and saved tests initialize temporary context and can run filters without a saved chat ID. Each independent stateless call starts fresh; use a persisted chat for a multi-turn interview. The API also supports caller-held prompt_context for trusted backends. Use preview-filters for a no-model sample. System-prompt and filter edits apply to new conversations. A legacy conversation with no recorded system prompt asks for a new chat rather than inventing its original instructions. Editing or disabling filters never rerolls existing interviews. In the UI, use Advanced Mode > Prompt filters. The separate privacy sanitizer is future work, not an available filter.
