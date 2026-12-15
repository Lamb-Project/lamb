
### Learning scenarios (AAC, 0.7)

A learning scenario is optional, personal teaching context shared across AAC conversations. It is distinct from an assistant test case. Use inline text; none of these commands requires a local file.

```bash
lamb learning-scenario create "Introduction to attention" --content "Learners: beginners. Goal: explain Q, K and V."
lamb learning-scenario list
lamb learning-scenario get SCENARIO_UUID
lamb learning-scenario update SCENARIO_UUID --revision 1 --content "Revised goals"
# Optional structured course link; this does not grant Moodle permissions.
lamb learning-scenario update SCENARIO_UUID --revision 2 --moodle-course-id 10
lamb learning-scenario update SCENARIO_UUID --revision 3 --moodle-course-id none
lamb learning-scenario duplicate SCENARIO_UUID --title "Another course"
lamb learning-scenario default SCENARIO_UUID
lamb aac start --scenario default
lamb aac start --scenario SCENARIO_UUID
lamb aac start --scenario none
lamb learning-scenario selected SESSION_UUID
lamb learning-scenario select SESSION_UUID none
lamb learning-scenario remove SCENARIO_UUID --revision 2
lamb learning-scenario default none
```

Commands return JSON. Read the current revision before updating or removing; stale revisions return a conflict and require review. Duplication creates an independent document. Removal archives the document, clears its default selection, and preserves historical conversations. Changing the default does not change existing conversations. Selecting context requires an idle session without a pending approval. AAC applies changed context once on the next eligible turn, preserving conversation history.

Omitting `--scenario` starts empty. The frontend new-conversation picker offers Empty, Default (when configured), or a saved scenario. AAC writes require approval of the proposed command. The authenticated API keeps file paths out of the command contract; Library-backed storage is planned for 1.0-alpha (#484).

## Using a grading assistant from an application

For a grading assistant that uses OpenAI or Ollama, choose a model with a
temperature control. In Creator, enable **Advanced Mode** and choose
**Lowest**. With the CLI, replace `42` with the assistant ID.

```sh
lamb assistant update 42 --temperature lowest
lamb assistant get 42
```

The Creator update route is `PUT /creator/assistant/update_assistant/42`.
The equivalent partial JSON request keeps the other assistant settings.

```json
{"metadata":"{\"temperature\":\"lowest\"}"}
```

Save and publish the assistant. If your organization enables API access,
create a teacher key limited to this assistant and use it as the bearer
credential in the application. Keep the key on the server. Send the assistant
ID and the messages to `POST /v1/chat/completions`.

```json
{
  "model": "lamb_assistant.42",
  "messages": [{"role": "user", "content": "print(2 + 2)"}],
  "stream": false
}
```

The preset is stored on the assistant and applies to subsequent calls made
with the same key, including streaming calls. Unpublishing the assistant ends
access through that key while it remains unpublished.

| Preset | Behaviour on a model that supports temperature |
| --- | --- |
| `lowest` | Sends zero. Ollama receives `options.temperature`. |
| `standard` or omitted | Keeps the existing default. Remove per-request sampling fields. Unsupported fields return HTTP 400 with a path in `error.param`. |
| `high` | Sends 1.2 in this release candidate. |

Use `lamb assistant update 42 --temperature standard` to restore the default.
Numeric presets are rejected. LAMB omits temperature for models it recognizes
as incompatible, including o3. A client cannot override the assistant's
preset by including a sampling value in the chat request. See the
[full chat request fields](../backend/lamb/completions/README.md#public-chat-request-fields)
for the JSON and multipart formats.

Zero reduces sampling variation. Grades can still vary. Compare repeated
runs on a fixed set of synthetic submissions and record changes in the model,
rubric, prompts or retrieved sources before using the results for assessment.

## Assistant test cases

See [six prompt instructions and a comparison using the CLI](prompt-snippets.md) for a classroom example.

A learning scenario describes creator context. A test case stores an assistant input and expected behaviour; a test run records its execution. Use `lamb test cases ASSISTANT_ID`, `lamb test case-detail CASE_ID ASSISTANT_ID`, `lamb test delete-case CASE_ID ASSISTANT_ID`, and `lamb test run ASSISTANT_ID --case CASE_ID`. Create and update remain `lamb test add` and `lamb test update`. The old `scenarios`, `scenario-detail`, `delete-scenario` commands and `--scenario` option remain compatibility aliases. Existing saved IDs, API paths and JSON fields are unchanged.
