# Use a course model from your own tools

[Instructor guide](instructor.md) · [Deployment guide](../installation/token-dealer.md)

Open **LLM access** in your course. You need a personal course key, the gateway's base URL and one model name. You can reopen this page for the URL, model names and balance. The key itself appears only once.

## Get connected

1. Read the data-use notice and check the timetable. Ask the contact in the notice what material you may send if you are unsure.
2. Acknowledge the notice and choose **Get my key**. Use **Copy key** and save it in your tool's secret storage. If the LMS blocks automatic copying, copy the selected text manually.
3. Choose **Copy base URL** and **Copy model name**. For the examples below, replace `https://gateway.example.org/v1` and `course-model` with those exact values. Keep the final `/v1` only once.
4. Choose one approved tool below. Select the course model explicitly. Start with a short message in an empty workspace. The test uses some of your allowance.

Keep the key out of chat messages, screenshots, submissions and shared project files. A coding tool can send open files, selected text or project context. Check what it attaches before you send.

## Choose a tool

### VS Code chat

Run **Chat: Manage Language Models**. Select **Add Models** and **Custom Endpoint**. Name the group, enter the key at the credential prompt and choose **Chat Completions**. In the generated configuration set the model ID and URL. If it asks for the full request URL, append `/chat/completions` to your base URL. Keep the generated credential reference. Save and select this model in chat. Your administrator may limit available providers. See [VS Code custom endpoints](https://code.visualstudio.com/docs/agent-customization/model-providers).

### Continue in VS Code

Open Continue's local `config.yaml`. Add the following entry to the `models` list. If the list already exists, omit the first line and match its indentation.

```yaml
models:
  - name: Course
    provider: openai
    model: course-model
    apiBase: https://gateway.example.org/v1
    apiKey: ${{ secrets.LAMB_COURSE_KEY }}
    roles:
      - chat
```

Put `LAMB_COURSE_KEY` in your private local secrets file. Continue supports `~/.continue/.env`. A project file with a setting of the same name can take precedence. Check the active profile before choosing **Course**. See [Continue's provider settings](https://docs.continue.dev/customize/model-providers/top-level/openai) and [local secret lookup](https://docs.continue.dev/faqs).

### Cline

In provider settings choose **OpenAI Compatible**. Enter the base URL, key and model ID from your activity. If you use separate planning and acting providers, check both. Start with a simple chat task. Check that the selected model supports tools before enabling actions. See [Cline's provider guide](https://docs.cline.bot/provider-config/openai-compatible).

### Aider

From an approved project, use Bash. Replace the sample address and the name after `openai/`. The key prompt is hidden. Close Aider to leave this temporary shell.

```bash
(
  export OPENAI_API_BASE='https://gateway.example.org/v1'
  IFS= read -rs -p 'Paste your course key and press Enter ' OPENAI_API_KEY || exit 1
  printf '\n'
  export OPENAI_API_KEY
  aider --model 'openai/course-model'
)
```

Here `openai/` selects the protocol in Aider. Your course model can run locally at the school. See [Aider's compatible API settings](https://aider.chat/docs/llms/openai-compat.html).

### Zed

Run **agent: open settings**. In the provider list choose **Add Provider** and the OpenAI-compatible option. Enter a name, API URL and model ID. Get the context window size from your instructor. It describes how much the model can process in one request. Your personal course allowance is a separate limit. Save the key through the provider's credential control and select the new model. See [Zed's API access guide](https://zed.dev/docs/ai/use-api-access).

### Cursor

Check with your instructor before entering a key. The vendor's [current key policy](https://cursor.com/docs/settings/api-keys) describes routing requests and keys through its own servers. A campus-only gateway can be unreachable from there.

If the institution permits that route and your version offers **Override OpenAI Base URL**, open **Settings > Models**, enable the override and enter the course URL. Check that the override is active before entering your course key. Add the exact model and select it. If the override is absent or verification tries a different model, use a different approved client. Never submit the course key to a default provider address. The [vendor support discussion](https://forum.cursor.com/t/how-to-adjust-settings-for-custom-added-models/173253) describes version and team restrictions.

### Claude Code

First confirm that your course model supports the Messages API and your instructor permits this client. Expand the model in the activity, then **Start Claude Code**. Copy the command and run it in Bash in an approved workspace. Paste your personal key only at the hidden prompt. The command uses the gateway root for `ANTHROPIC_BASE_URL`, sets `ANTHROPIC_MODEL` and prompts for `ANTHROPIC_AUTH_TOKEN`. Verify the gateway and model in `/status` before working. Exit the session to discard those temporary settings. See [Claude Code's gateway guide](https://code.claude.com/docs/en/llm-gateway-connect) and [model selection](https://code.claude.com/docs/en/model-config).

## If it stops working

| What you see | What to check |
|---|---|
| The tool cannot reach the server | Check the URL, campus network or VPN, and any restrictions on traffic through the tool vendor. |
| A model is missing | Copy the exact name from the activity. Ask whether it supports your tool's request format. |
| The activity is closed or blocked | Check the next opening time or contact your instructor. A replacement cannot remove a block. |
| The allowance is exhausted | Check the current time slot, your total and the shared class pool. Only the time slot refills automatically. Usage figures can lag behind a request. |
| The key was lost or exposed | Reopen the activity and choose **Replace my key**. Update each tool. The old key stops working and prior usage carries over. If a replacement fails, ask your instructor to block access. |
| The browser says the key changed | An earlier form may refer to a key already replaced. Reopen the activity before acting again. |

To separate a tool problem from a gateway problem, open **Test with curl** under your model. Run the command in Bash during an open window. It sends a short greeting. If it fails, give your instructor the time, model and error message with credentials removed.
