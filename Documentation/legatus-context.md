# Setting a LEGATUS context window

An advertised model capacity may be higher than the window configured on your server. Check the serving configuration for the chosen model and deployment. Use the actual window in tokens. LEGATUS requires at least 32,768 for this setting, recommends 65,536, and accepts larger windows. Changing the LAMB setting does not reconfigure a provider.

## Organization settings

The organization can opt in for its current LEGATUS model. Existing installations have no new limit until an administrator sets one. The regular organization model is used when LEGATUS inherits it. Each profile is bound to the provider, endpoint and model. The endpoint identifier is an opaque change detector supplied by the settings reader. API keys can rotate independently. Recheck the window after an endpoint or model change, including changes to an inherited model. A stale profile blocks the affected calls until corrected or removed. Review it manually if the service changes window behind an unchanged URL.

The LEGATUS settings API accepts a single `context_budget` alongside the other settings. For example, take `endpoint_id` from the current `context_endpoints[provider]` in the GET response and replace the example model with the selected model.

```json
{
  "provider": "ollama",
  "model": "my-deployment",
  "endpoint_id": "<current endpoint identifier>",
  "window": 65536,
  "operating_limit": 49152,
  "output_reserve": 3072,
  "reasoning_reserve": 1024
}
```

All counts are whole tokens. The operating limit can be smaller than the window. Reserve room for the visible answer and any provider reasoning. In this example the estimated input can occupy up to 45,056 tokens. The combined output ceiling is 4,096 tokens. The provider controls how it uses those tokens. Use zero reasoning reserve if appropriate. Leave room for both input and output. A PUT that omits the profile preserves the current one and checks it against the saved target. Send `"context_budget": null` to remove it explicitly.

There is no global fallback or shared catalogue of limits. A different helper model requires its own sizing. The main limit applies to short approval, translation and document reading requests only when they use the same destination. Independently configured helpers keep their existing limits.

## How to read the measurements

For each main request LEGATUS counts the complete proposed input after reducing completed turns, including instructions, scenario, tools, messages and options. A tokenizer-independent approximation uses letter runs, digits, spaces, other bytes and framing. It starts with 15% headroom and increases its margin using the highest of up to eight recent ratios of provider input tokens to the initial estimate in this conversation. An exactly matching previous input can reuse its measured token count with 10% headroom, plus a separate estimate for any new messages. This discount cannot halve the initial estimate further. No tokenizer downloads or extra model calls are required.

These are estimates. Provider templates, languages and tokenizers differ. A refusal before sending protects the request about to be made. Earlier rounds may already have read data or completed actions. Check them before asking again. Keep the original conversation for outstanding confirmations. A model that runs out of output space can produce an incomplete answer. LEGATUS discards incomplete tool calls in this case. Ask for a shorter answer.

Where private session logging is enabled, run the following from the backend directory.

```sh
python -m lamb.aac.context_report /path/to/private/session/logs
```

Check the fixed prompt and tool schema sizes before trimming useful conversation history. Compare estimates, actual prompt usage when supplied, local refusals and provider rejections separately. Missing provider counts remain unknown. A drop of more than 20% despite an identical prefix can indicate truncation or incremental accounting. It is excluded from calibration. Neither the estimate nor a successful request can prove that every provider read every input token. The calibration record holds counts and fingerprints only. Treat the underlying conversation and logs as private.


## Start again after a size refusal

A fresh conversation can help when earlier turns take up too much space. If the first short request also fails, check the configured limit, the instructions, the selected scenario and the tool schemas. Opening more conversations cannot shrink those inputs. If the model ran out of room for the answer, try a shorter answer first.

Recovery is optional. Review which language, execution mode, assistant, learning scenario, chart and recent result references will carry over. Only the three most recent distinct saved results are considered. A result stays private and can expire. Checking it may require confirming the current Moodle role. The new conversation starts idle with the current organization policy. It keeps references to verified evidence. You still need to describe what you want to do next. Prior conversation text, files, tasks, changes, undo records and workflow instructions stay in the original conversation.

An outstanding approval stays attached to the original action in the original conversation. Open it there to inspect, approve or cancel it. A confirmation to create a conversation gives no authority to perform that action.

For API clients, a size stop returns HTTP 413 with `X-LAMB-Error` and `X-LAMB-Recovery` or an SSE event with `code` and `recovery`. Use the following sequence for `new_conversation`. The output limit uses `shorter_answer`.

1. GET `/creator/aac/sessions/{session_id}/continuation` under the same signed-in organization. Show the proposed selections, any omissions and the pending-action notice.
2. On explicit confirmation, POST only `{"revision":"<preview revision>"}` to that same path. A changed source, access or scenario can require another preview. On HTTP 409, check that the source is idle and review it again.
3. Open the returned session ID. Retrying an unchanged confirmation after a lost response returns the existing session and preserves any later work in it. Starting the conversation sends no prompt to the model.
