# Completion system-prompt context (0.9)

The completion workflow initializes the assistant's base system prompt once per
conversation, applies conversation-start filters, and reuses that prompt for all
later turns. This includes assistants without filters and every prompt processor.
RAG, prompt-template expansion and message assembly still run on every request.
Edits to base instructions or filters affect new conversations.

## Public chat request fields

Both `POST /v1/chat/completions` and `POST /chat/completions` require a bearer
key with access to the selected assistant. Use JSON and supply exactly one
message source. The generated OpenAPI request schemas cover both routes.

| Field | Accepted value |
| --- | --- |
| `model` | Required assistant identifier such as `lamb_assistant.42`, or an assistant name. |
| `messages` | Nonempty array of objects with only `role` and `content`. Use `user`, `assistant` and optionally one leading `system` message with text. See the context rules below. |
| `prompt` | Legacy text alternative to `messages`. |
| `params.prompt` | Legacy text or a nonempty array of strings joined with spaces. Supply this in place of `messages` or `prompt`. |
| `stream` | Boolean, false by default. True requests server-sent events. |
| `stream_options.include_usage` | Boolean for streaming requests. True asks for a final usage event when the connector reports counts. |
| `conversation_id` | Existing conversation ID for this key and assistant. Stored history takes precedence. The last user message supplies the new turn. |
| `return_prompt_context` | Boolean. True requests the initialized context on a stateless call. |
| `prompt_context` | Return the exact context object from a previous call. Use this independently of saved conversation IDs. |

Message content can be text or a nonempty list of parts. A text part contains
`{"type":"text","text":"Describe the graph"}`. An image part contains
`{"type":"image_url","image_url":{"url":"https://example.org/graph.png"}}`.
The URL may be a data URL. Optional `image_url.detail` accepts `low`, `high` or
`auto`. Image handling depends on the selected assistant and provider.

For multipart uploads, send one JSON request in `data`. Legacy clients can
send it in `messages`. Alternatively, send `model`, a JSON array in `messages`
and an optional `stream` field containing `true` or `false`. Attach PNG, JPEG,
GIF or WebP images under `file`, `files`, `image` or `images`. Repeated images
are appended in order to the last user message. The combined upload ceiling
is 50 MiB. A deployment proxy can impose a smaller limit.

An unsupported field returns HTTP 400 before the assistant runs. The
`error.param` path identifies the field, including nested fields such as
`messages[1].tool_calls`. This applies to tool use, per-request generation
options such as `temperature`, `seed`, `top_p`, `stop`, `max_tokens` and
`response_format`, and any other fields omitted from this contract.
Clients upgrading from a version that ignored these options must remove them.
The instructor's temperature preset continues to apply.

```json
{"error":{"message":"tools: Unsupported field.","type":"invalid_request_error","param":"tools"}}
```

Successful responses include a unique `X-Request-Id`. LAMB does not advertise
a proxy organization, processing time, OpenAI version or rate limit on this route.

## Saved conversations

Creator chat and native student chat retain context through their verified
conversation adapters. API-key callers may use `POST /v1/conversations` and pass
the returned `id` as `conversation_id` to `/v1/chat/completions`. Existing random
values from #553 are retained. Storage keeps the existing schema-35 table name
`prompt_filter_states` for compatibility; lifecycle code is now in
`conversation_state.py`.

Older chats with no retained prompt, including the old unfiltered `null` sentinel,
can continue when the assistant has no enabled prompt filters. The first
continuation atomically saves the assistant's current system instructions while
preserving the conversation and its messages. Later turns, reloads and restarts
reuse that saved prompt, even if the assistant is edited. This restores access
to the conversation; it does not reconstruct unavailable historical instructions.
If filters are enabled, a missing scenario still returns 409 asking for a new
conversation, to avoid silently drawing new random values. Existing retained
prompts and realized scenarios are never overwritten by this compatibility path.

### When an answer stops

The classroom saves the question while the answer is being written. Opening
the chat during this interval returns `answer_pending: true`. If the connection
drops, the chat checks the saved conversation before offering a retry. **Check
saved answer** repeats only that read. It never submits the question again.

* **Stop** keeps any answer text already received and marks it incomplete. A
  transport that ends without a completion marker can also leave an interrupted
  answer. A question with no answer remains visible if the learner stopped it.
* **Provider failure** restores the previous student or API conversation. The
  draft and uploaded files are available for a deliberate retry in the student
  tab. The failed exchange stays out of the next model request. The call log
  records the failure. An upstream refusal returns 502, a timeout 504. After an
  HTTP stream starts, look for the error event and the absence of a success
  marker. Ollama uses the configured timeout for connection and read inactivity
  while streaming, so a long answer can continue while data arrives.
* **Creator tests** retain the teacher's question and any actual answer text.
  Incomplete replies carry a warning in the reopened transcript. The warning
  and provider diagnostics stay out of subsequent model requests.

## Calls without a saved conversation ID

A fresh single-turn completion works without an ID, including enabled filters.
To continue using caller-held context, an authorized backend may request:

```json
{
  "model": "lamb_assistant.42",
  "messages": [{"role": "user", "content": "What is your budget?"}],
  "return_prompt_context": true,
  "stream": false
}
```

The response includes `prompt_context` alongside the ordinary completion fields:

```json
{
  "version": 1,
  "assistant_id": 42,
  "organization_id": 3,
  "system_prompt": "The initialized instructions for this conversation."
}
```

Retain that exact object and send it as `prompt_context` with subsequent requests
and their conversation history. It is checked against the selected assistant and
organization. Do not combine it with `conversation_id` or a signed native-chat
reference. With `stream: true`, opting in emits an initial SSE `data` chunk with
`choices: []` and `prompt_context`; subsequent chunks use the normal connector
format. No prompt context is returned unless requested. The payload is limited to
100,000 prompt characters.

For compatibility, an authorized stateless API backend may supply one leading
`system` message instead. That message is treated as already initialized and is
not filtered; the adapter removes it from history and supplies it as the base
prompt. Use either this form or `prompt_context`, not both. Other caller-supplied
`system` or `developer` messages are rejected. A request containing prior assistant
answers without initialized context or a saved conversation returns 409. A request
without such history or context is a fresh call; the caller must retain context
when retrying or sending only the latest message of an existing conversation.

Saved evaluation fixtures explicitly initialize ephemeral context, even when the
fixture includes multiple turns. In-process callers can retain a `PromptContext`
object across calls using `run_lamb_assistant(..., prompt_context=context)`.

## Suggested prompt templates in Creator

An enabled RAG module may declare a dictionary in its own Python file.

```python
PROMPT_TEMPLATES = {
    "en": "Reading material\n{context}\n\nQuestion\n{user_input}",
    "ca": "Material de lectura\n{context}\n\nPregunta\n{user_input}",
}
```

Discovery advertises each module under `rag_prompt_starters`. Its keyword is its
unique module name. Creator tries the selected locale, its base language and
English in that order. A plugin without a matching starter keeps working.
Each suggestion is checked against the `simple_augment` requirements on discovery.
Each template is limited to 8,192 characters. Existing assistants still use
their own templates. Runtime substitution uses the existing `{context}` and
`{user_input}` placeholders for one active source. Keywords identify plugins
for future composition and have no substitution semantics yet.

On a new assistant with the original shipped default, changing language or
source updates the suggestion until the teacher edits the text. An import,
a saved template or a custom organization default also stops automatic changes.
Teachers can preview the suggested text and explicitly replace their draft.
Switching temporarily to a rubric fixes the field to `{user_input}` and
returning restores a custom draft. The rubric goes in the system prompt.

## Trust and processor compatibility

Caller-held context is for trusted backends. Creator API keys remain limited to
their own published assistants; service keys carry the service's existing scope.
The caller owns authoritative history, permitted resets and intended behavior.
This context is not an authentication token and cannot grant resource access.
LAMB still enforces entry-point authentication, current permissions, conversation
ownership and organization isolation. Never expose service credentials or treat a
learner's browser as the authoritative source of teacher instructions.

Native student chat uses the verified activity session and the stored conversation.
Saved chats reject caller-supplied privileged message roles. Never put secrets in
a prompt or rely on it for authorization.

The assistant runner rejects the retired `metadata.task` field with HTTP 400 in
both streaming and ordinary mode. Chat clients can ask for a title in a normal
message. The selected assistant's instructions, retrieval and model still apply.

Processors receive the resolved base prompt in a request-local assistant copy.
The common dispatcher ensures one exact base system message is first, removing
exact duplicate copies produced by legacy processors. A processor may emit
separate dynamic system messages; these still change per request. Processors that
embed the base text inside another system message should separate it to avoid
repeating instructions. Filters never traverse assembled messages or RAG content.

## Ollama context windows for assistant chat

The Ollama connector sends `options.num_ctx` with every `/api/chat` request.
The administrator can set a different window for each model in an organization.
LAMB uses **4,096 tokens** when there is no override. This explicit value takes
precedence over the Ollama server default. Check existing deployments that
previously relied on a larger server default before upgrading.

Use the authenticated organization settings endpoint
`GET /creator/admin/org-admin/settings/api`. It returns
`ollama_context_default` and `ollama_context_windows`, including saved windows
when discovery is offline. Submit the full replacement map with `PUT` to the same endpoint.

```json
{
  "ollama_context_windows": {
    "tutor:latest": 32768,
    "summary:small": 8192
  }
}
```

Omit the field to retain existing overrides. An empty object clears them.
Use the exact model IDs, including tags, and positive integer token counts.
LAMB selects the window for the model that will actually run, including a
configured fallback. Request fields and uploaded assistants cannot supply it.
When present, the connector also sends temperature, top-p and top-k under
`options`. The chat client cannot override the teacher's temperature preset.

Allow room for instructions, retrieved text, uploads, earlier messages and
the reply. For example, test a 32,768-token window for a 20,000-token input
on a model and host that support it. Larger windows can increase memory use.
An explicit window alone cannot guarantee that a model keeps all instructions.
After changing the setting, check a long representative prompt with a unique
instruction only in its system message. Verify the response and inspect the
model's reported input count. See [Ollama context length](https://docs.ollama.com/context-length)
and [chat request options and counters](https://docs.ollama.com/api/chat).

This setting applies to the LAMB Ollama connector. LEGATUS uses a separate
OpenAI-compatible client with its own context budget.
