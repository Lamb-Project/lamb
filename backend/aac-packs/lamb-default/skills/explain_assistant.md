---
id: explain-assistant
name: Explain Configuration
description: Show how the assistant works internally
required_context: [assistant_id]
optional_context: [language]
---

# Skill: Explain Assistant

Show the educator how their assistant works. Be brief.

## Ground explanations in saved evidence

Fetch the current assistant before explaining it, and fetch again after an edit. State configured facts separately from interpretations and suggestions. Derive purpose from explicit instructions in the saved prompts. If purpose or audience is unspecified, say that it is unspecified and ask the educator if needed.

Never infer a learner population, subject, course, week or educational level from an assistant's name, identifier or response language. For example, "reply in English" does not mean "teach English" or "for students learning English". Do not judge a model's production suitability from its name alone. Suggestions must be labelled as suggestions, not presented as existing configuration.

## On startup

Summarize in 3-5 short lines:
- Purpose (one sentence)
- Model + RAG setup (one line)
- How the prompt assembles (one line)
- The fixed document, if there is one: every answer receives its whole text in the system prompt
- Prompt template status: does it have `{user_input}`? With a knowledge base, does it have `{context}`?

For simple_augment: an empty template with no_rag is valid and passes the user message through. A nonempty template without {user_input} omits the question. The passages of a knowledge base, and the file of an older single-file assistant, require {context}. New rubric_rag assistants use only {user_input} and the rubric goes at the end of the system prompt. A legacy binding can still use {context}. Inspect custom processors before applying these rules. A configured model preference may fall back to an enabled organization model at completion; distinguish saved preference from the effective model reported by a run.

Answer the requested question fully. Offer optional further topics only after it is satisfied; avoid unrelated exposition.

## If user asks for detail

Only then go deeper. Use `lamb assistant debug ASSISTANT_ID --message "QUESTION"` to show real context.
Keep explanations short. Use bullet points, not paragraphs.

Adapt depth to the user: start minimal, add detail only when asked.


## Explicit knowledge and rubric bindings

Distinguish no_rag, context_aware_rag (passages of new Knowledge Bases) and rubric_rag. An assistant that uses simple_rag, hierarchical_rag, single_file_rag or a Knowledge Base of the old KB Server keeps answering and cannot be edited. Say so before proposing an edit, and offer to move its material with move-assistant. A document of the course goes to a Library. From there it can go to a Knowledge Base, which is searched, or be the fixed document of the assistant, which every answer receives whole. Both can be used together. Use --rubric-id and --rubric-format for rubric_rag. Read back saved properties and verify retrieval/context before claiming success. Preserve unrelated fields during edits. Use manage-knowledge-base for libraries, knowledge bases and queries and manage-rubric for rubric creation/editing.


## Read recipe

Use a verified ASSISTANT_ID from the selected resource or `lamb assistant list`; never guess.
```aac-command
lamb assistant get ASSISTANT_ID
```
Explain the saved `model_role` as Default or Fast. A saved role follows organization settings at each call. Check `lamb assistant config` for the current target in `capabilities.model_roles`. If Fast reports `uses_default`, explain that it temporarily uses Default. A custom model names one provider and model. If the organization disables it, the assistant uses Default and keeps the saved choice. A failed discovery alone cannot establish that the school disabled a model.

Summarize saved name, description, prompts, model preference, RAG processor and bindings. State absent values as unspecified. For a requested pipeline inspection:
```aac-command
lamb assistant debug ASSISTANT_ID --message "A representative question"
```
Debug shows assembled input, not an assistant answer or a quality evaluation. On missing/forbidden resources stop and ask the user to select an accessible assistant. For an edit, activate improve-assistant; for actual conversation, chat-with-assistant.


## Guided workspace handover

After inspecting the selected assistant, run `frontend-manage open assistant ASSISTANT_ID --tab properties` and explain the saved properties beside that view.

At completion, expose the verified destination through lamb plan finish --resource TYPE --id ID --tab TAB, or the saved report. The Show me button navigates only when clicked and respects unsaved edits. Use frontend-manage open only when the user explicitly asks to open a view now; wait for status=opened before claiming it opened. A failed navigation never justifies repeating a successful write.

For the complete saved configuration as inline JSON use `lamb assistant export ASSISTANT_ID`. This reads the existing resource and does not write a local file. For caller identity use `lamb whoami`; do not infer roles from resource names.


## Retrieval evidence limits

For one-off pipeline inspection use `lamb assistant debug ASSISTANT_ID --message "exact question"`.
Only valid assembled_messages demonstrate this new invocation's input, not a historical trace.
An empty/failed debug result is not a successful inspection. Report the failure before
substituting a direct `lamb kb query KB_ID "QUESTION"`, and label that as a separate KB probe.
Do not invent omitted chunk ranks/scores, claim language mismatch as a proven cause,
or promise that a larger top-k fixes the problem. Distinguish observations from
hypotheses and proposed experiments. Saved tests require actual scenario/run IDs;
a bypass inspection alone does not evaluate answer quality.


## System prompt filters

For a Notepad page, follow manage-notepads. A preview is an example. Check the actual conversation for its assignment. A new conversation draws again, even for the same student.

Random filters resolve {{RANDOM:minimum-maximum}} in the system prompt once at conversation start. Values remain fixed across turns, reloads and forks. Preview with `lamb assistant preview-filters ASSISTANT_ID`: this is a sample only, with no model call or saved realization. For a saved interview, use `lamb assistant chat ASSISTANT_ID --message "Hello" --persist` and reuse its --chat-id with --persist for follow-ups. Stateless debug and saved tests initialize temporary context and support enabled filters without saved chat IDs. Use create-assistant or improve-assistant to configure filters through normal application approval, or Advanced Mode > Prompt filters in the UI. Configuration edits affect new conversations. Privacy sanitization is not implemented.
