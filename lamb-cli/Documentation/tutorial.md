# lamb-cli Tutorial

A hands-on guide to managing your LAMB platform from the terminal.

## Prerequisites

- A running LAMB server (local or remote)
- lamb-cli installed (`pip install -e ".[dev]"` from the `lamb-cli/` directory)
- A creator account on the LAMB platform

## 1. Connect to a Server

First, check that your LAMB server is reachable:

```bash
lamb status
# Server is running at http://localhost:9099
```

If your server is somewhere else, specify the URL:

```bash
lamb status --server-url https://lamb.university.edu
```

**Tip:** You can also set the server URL via environment variable:

```bash
export LAMB_SERVER_URL=https://lamb.university.edu
```

## 2. Log In

```bash
lamb login
```

You'll be prompted for your email and password. To skip the prompts (useful for scripting):

```bash
lamb login --email you@example.com --password yourpassword
```

To connect to a specific server and log in at the same time:

```bash
lamb login --server-url https://lamb.university.edu
```

The server URL is saved — you won't need to pass it again.

Verify your session:

```bash
lamb whoami
```

This shows your user info, role, and organization permissions.

## 3. Where Are My Credentials Stored?

After login, your session token and config are saved locally:

| Platform | Location |
|----------|----------|
| macOS    | `~/Library/Application Support/lamb/` |
| Linux    | `~/.config/lamb/` |
| Windows  | `C:\Users\<you>\AppData\Local\lamb\` |

Two files live there:
- `credentials.toml` — your auth token and user info (permissions restricted to your user)
- `config.toml` — server URL and output preferences

To log out and clear your credentials:

```bash
lamb logout
```

## 4. Working with Assistants

### List your assistants

```bash
lamb assistant list
```

### Check available connectors and models

Before creating an assistant, see what's available on your server:

```bash
lamb assistant config
```

This shows all connectors (e.g. `openai`, `ollama`), their models, prompt processors, RAG processors, and your organization's defaults. For machine-readable output:

```bash
lamb assistant config -o json
```

### Create an assistant — Interactive Wizard

The easiest way to create a fully configured assistant is the interactive wizard. When you run `create` from a terminal without any configuration flags, the wizard starts automatically:

```bash
lamb assistant create "Math Tutor" \
  --description "Helps students with algebra and calculus" \
  --system-prompt "You are a patient math tutor. Explain concepts step by step."
```

The wizard walks you through each setting with numbered menus:

```
--- Assistant Configuration Wizard ---

Select a model role
  1. default (default)
  2. fast
  3. specific
Choose [default]: 1

Select a prompt processor:
  1. simple_augment (default)
  2. context_augment
Choose [simple_augment]:

Select a RAG processor:
  1. no_rag (default)
  2. context_aware_rag
  3. rubric_rag
Choose [no_rag]:

Enable vision? [y/N]:
```

You can also force the wizard with `--interactive` / `-i`:

```bash
lamb assistant create "My Bot" -i
```

### Choose the assistant model in a script

An assistant follows the organization's Default or Fast model at each call. If Fast is unavailable, the assistant uses Default until Fast returns. To save a specific model, use both named options. The wizard shows the provider and model lists only after you choose `specific`.

```bash
lamb assistant create "Math Tutor" --model-role default
lamb assistant create "Quick Bot" --model-role fast
lamb assistant update 42 --model-role fast
lamb assistant update 42 --connector openai --llm gpt-4o
```

A named model that the school disables falls back to the organization default at completion. The next edit in Creator proposes Default. A role survives export and import. A named assistant imported in Creator starts on the destination organization's Default.

### Create an assistant with flags

For CI/CD and scripts, pass configuration directly as flags:

```bash
lamb assistant create "Math Tutor" \
  --description "Helps with algebra" \
  --system-prompt "You are a math tutor." \
  --connector openai \
  --llm gpt-4o-mini \
  --prompt-processor simple_augment \
  --rag-processor no_rag
```

If you only specify some flags, the rest are filled from your organization's server defaults:

```bash
# Only specify the model — connector, processors come from org defaults
lamb assistant create "Quick Bot" --llm gpt-4o
```

Additional options:

```bash
# Enable vision capability
lamb assistant create "Vision Bot" --connector openai --llm gpt-4o --vision

# Set RAG parameters
lamb assistant create "RAG Bot" --rag-top-k 5 --rag-collections "collection1,collection2"
```

For longer system prompts, use a file:

```bash
lamb assistant create "Essay Coach" \
  --description "Writing feedback assistant" \
  --system-prompt-file ./prompts/essay-coach.txt \
  --connector openai --llm gpt-4o-mini
```

### View assistant details

```bash
lamb assistant get <assistant-id>
```

The detail view shows the full configuration including connector, LLM, prompt processor, and RAG processor extracted from the assistant's metadata.

### Update an assistant

Only the fields you pass will change:

```bash
lamb assistant update <assistant-id> --name "Advanced Math Tutor"
lamb assistant update <assistant-id> --system-prompt "Updated instructions..."
```

You can also update the LLM configuration. The CLI fetches the current metadata and merges your changes:

```bash
# For an assistant with a named model, keep the same connector and processors
lamb assistant update <assistant-id> --llm gpt-4o

# Enable vision on an existing assistant
lamb assistant update <assistant-id> --vision

# Change the RAG processor
lamb assistant update <assistant-id> --rag-processor context_aware_rag
```

Or re-configure everything with the interactive wizard:

```bash
lamb assistant update <assistant-id> --interactive
```

### Publish and unpublish

Publishing makes the assistant available to end-users in the chat interface:

```bash
lamb assistant publish <assistant-id>
lamb assistant unpublish <assistant-id>
```

### Delete an assistant

```bash
lamb assistant delete <assistant-id>
```

You'll be asked to confirm. To skip the prompt (useful in scripts):

```bash
lamb assistant delete <assistant-id> --confirm
```

### Export an assistant

Save the full configuration as JSON:

```bash
lamb assistant export <assistant-id> -f backup.json
```

## 5. Working with Knowledge Bases

Knowledge bases let your assistants answer questions using your own documents — lecture notes, textbooks, lab manuals, web pages, videos.

### Create a knowledge base

```bash
lamb kb create "CS101 Readings" --description "Intro to Computer Science course materials"
```

### List your knowledge bases

```bash
lamb kb list
```

### Put the documents in a library

A knowledge base is built from documents of a library. Import each document once and use it in as many knowledge bases as you need.

```bash
lamb library create "CS101 documents"
lamb library upload <library-id> syllabus.pdf chapter1.pdf
lamb library import-url <library-id> --url https://example.com/article
lamb library import-youtube <library-id> --url "https://youtube.com/watch?v=abc123"
lamb library items <library-id>
```

### Add them to the knowledge base

```bash
# Some of them
lamb kb add <kb-id> <library-id> <item-id> <item-id>

# The whole library, waiting until it is ready
lamb kb add <kb-id> <library-id> --all --wait
```

LAMB prepares the documents in the background. See how they are going with:

```bash
lamb kb documents <kb-id>
```

`failed` comes with the reason. Add the same document again to retry.

### Query a knowledge base

```bash
lamb kb query <kb-id> "What is Big-O notation?" --top-k 10
```

If an answer is missing, look at how the document was cut:

```bash
lamb kb passages <kb-id> <item-id>
```

### Rebuild a knowledge base

Do this when your organization changes its embedding model, or to try another passage size. The knowledge base answers as before until the rebuild ends.

```bash
lamb kb rebuild <kb-id> --passage-bytes 800 --wait
```

### Share a knowledge base

Let other creators in your organization use your KB:

```bash
lamb kb share <kb-id> --enable
```

See shared KBs from others:

```bash
lamb kb list-shared
```

Disable sharing:

```bash
lamb kb share <kb-id> --disable
```

### Remove a document

It stays in its library.

```bash
lamb kb remove <kb-id> <item-id>
```

### Delete a knowledge base

```bash
lamb kb delete <kb-id> --confirm
```

## 6. Knowledge bases on the old KB Server

Assistants made before LAMB 1.0 may use knowledge bases on the old KB Server. `lamb kb list` marks them. You can see, query, share and delete them, and delete their files with `lamb kb delete-file`. They take no new documents.

Such an assistant, or one that uses a single file, keeps answering. Its settings cannot be saved with that material. Copy the material first, then change the same assistant:

```bash
lamb assistant move <assistant-id>            # what it uses and what is missing
lamb assistant move-prepare <assistant-id>    # copy to a library and a new knowledge base
lamb kb query <new-kb-id> "What is Big-O notation?"
lamb assistant move-switch <assistant-id>     # the assistant uses the new one
lamb assistant move-back <assistant-id>       # return to the earlier material
```

Nothing changes for students until `move-switch`. The links and chats of the assistant stay. A knowledge base that belongs to a colleague is copied by its owner with `lamb kb move-prepare <kb-id>`, and shared again.

## 7. Output Formats

Every list and detail command supports three output formats via `-o`:

### Table (default)

```bash
lamb assistant list
```

Produces a formatted table — great for browsing interactively.

### JSON

```bash
lamb assistant list -o json
```

Machine-readable output, ideal for piping to `jq`:

```bash
# Get just the names
lamb assistant list -o json | jq '.[].name'

# Count assistants
lamb assistant list -o json | jq length

# Find published ones
lamb assistant list -o json | jq '[.[] | select(.publish_status == true)]'
```

### Plain

```bash
lamb assistant list -o plain
```

Tab-separated values, one row per line — works with `awk`, `cut`, `grep`:

```bash
# Get the second column (names)
lamb assistant list -o plain | awk -F'\t' '{print $2}'

# Filter by name
lamb kb list -o plain | grep "CS101"
```

**Design note:** Data goes to stdout, messages go to stderr. This means you can safely pipe output without status messages mixing in.

## 8. List Available Models

See which LLM models are configured on the server:

```bash
lamb model list
```

## 9. Scripting and CI/CD

### Environment variables

For automation, use environment variables instead of `lamb login`:

```bash
export LAMB_SERVER_URL=https://lamb.prod.edu
export LAMB_TOKEN=eyJhbGciOiJIUz...

lamb assistant list -o json
```

### Exit codes

The CLI uses specific exit codes for scripting:

| Code | Meaning |
|------|---------|
| 0    | Success |
| 1    | Config or argument error |
| 2    | API error (server returned 4xx/5xx) |
| 3    | Network error (server unreachable) |
| 4    | Authentication error |
| 5    | Resource not found |

Example:

```bash
lamb status || echo "Server is down!"

lamb assistant get "$ID" 2>/dev/null
if [ $? -eq 5 ]; then
  echo "Assistant not found, creating..."
  lamb assistant create "New Bot" --connector openai --llm gpt-4o-mini
fi
```

### Putting it together

A simple script to back up all assistants:

```bash
#!/bin/bash
set -e

mkdir -p backups

for id in $(lamb assistant list -o json | jq -r '.[].assistant_id'); do
  lamb assistant export "$id" -f "backups/${id}.json"
  echo "Exported $id"
done
```

## 10. Getting Help

Every command has built-in help:

```bash
lamb --help
lamb kb --help
lamb kb add --help
lamb library upload --help
```

The version is printed to stderr on every command execution, so you always know which version you're running.

## 11. Managing Organizations (Admin)

Organization commands require admin privileges. They let you create, configure, and monitor the multi-tenant structure of your LAMB platform.

### List organizations

```bash
lamb org list
```

### Get organization details

```bash
lamb org get university-a
```

### Create an organization

```bash
lamb org create "University A" --slug university-a
```

To assign an administrator, promote a member who already belongs to that organization.

```bash
lamb org set-role university-a 123 admin
```

Enable self-signup with a key:

```bash
lamb org create "Open Lab" --slug open-lab --signup-enabled --signup-key secret123
```

### Update an organization

```bash
lamb org update university-a --name "University A (Renamed)"
lamb org update university-a --status inactive
```

### Delete an organization

```bash
lamb org delete university-a --confirm
```

### Export an organization

Save the full organization data (members, assistants, etc.) as JSON:

```bash
lamb org export university-a -f backup.json
```

### Set a user's role within an organization

```bash
lamb org set-role university-a user-123 admin
lamb org set-role university-a user-456 member
```

### View organization dashboard

```bash
lamb org dashboard
```

System admins can view a specific org's dashboard:

```bash
lamb org dashboard --org university-a
```

## 12. Managing Users (Admin)

User commands let org admins and system admins manage user accounts. System admins can pass `--org <slug>` to target a specific organization.

### List users

```bash
lamb user list
```

System admin targeting a specific org:

```bash
lamb user list --org university-a
```

### Get user details

```bash
lamb user get <user-id>
```

### Create a user

```bash
lamb user create alice@uni.edu "Alice Smith" password123
```

Create a user in disabled state:

```bash
lamb user create pending@uni.edu "Pending User" pass --disabled
```

### Update a user

```bash
lamb user update <user-id> --name "Alice Renamed"
```

### Enable and disable users

```bash
lamb user enable <user-id>
lamb user disable <user-id>
```

### Reset a user's password

```bash
lamb user reset-password <user-id> newpassword456
```

### Delete a user

```bash
lamb user delete <user-id> --confirm
```

## 13. Prompt Templates

Prompt templates let you save and reuse system prompts and prompt structures across assistants.

### List your templates

```bash
lamb template list
```

With pagination:

```bash
lamb template list --limit 10 --offset 20
```

### List shared templates

See templates shared by others in your organization:

```bash
lamb template list-shared
```

### Get template details

```bash
lamb template get <template-id>
```

### Create a template

```bash
lamb template create "Socratic Tutor" \
  --description "Ask guiding questions instead of giving answers" \
  --system-prompt "You are a Socratic tutor. Never give direct answers." \
  --prompt-template "Student question: {{question}}"
```

Share it with your organization immediately:

```bash
lamb template create "Essay Feedback" --shared \
  --system-prompt "Provide structured writing feedback."
```

### Update a template

```bash
lamb template update <template-id> --name "Improved Tutor"
lamb template update <template-id> --system-prompt "Updated instructions..."
```

### Duplicate a template

Copy an existing template (yours or shared):

```bash
lamb template duplicate <template-id>
lamb template duplicate <template-id> --new-name "My Copy"
```

### Share a template

```bash
lamb template share <template-id> --enable
lamb template share <template-id> --disable
```

### Export templates

Export one or more templates as JSON:

```bash
# To stdout
lamb template export 1 2 3

# To a file
lamb template export 1 2 3 -f templates-backup.json
```

### Delete a template

```bash
lamb template delete <template-id> --confirm
```

## 14. Assistant Analytics

View chat analytics and usage statistics for your assistants.

### List chats

```bash
lamb analytics chats <assistant-id>
```

Filter by user, content, or date range:

```bash
lamb analytics chats <assistant-id> \
  --user-id u123 \
  --search "algorithm" \
  --start-date 2024-01-01 \
  --end-date 2024-01-31
```

### View chat detail

See the full message history of a chat:

```bash
lamb analytics chat-detail <assistant-id> <chat-id>
```

### Usage statistics

Get aggregate stats for an assistant:

```bash
lamb analytics stats <assistant-id>
```

With a date range:

```bash
lamb analytics stats <assistant-id> --start-date 2024-01-01 --end-date 2024-01-31
```

### Activity timeline

See chat activity over time:

```bash
lamb analytics timeline <assistant-id>
lamb analytics timeline <assistant-id> --period week
lamb analytics timeline <assistant-id> --period month --start-date 2024-01-01
```

## 15. Chat

Chat with a learning assistant directly from the terminal.

### Single message

```bash
lamb chat <assistant-id> --message "What is Big-O notation?"
```

The response streams to stdout in real time.

### Interactive mode

Run without `--message` for a REPL:

```bash
lamb chat <assistant-id>
```

Type messages and see responses. Type `/quit` to exit.

### Continue a conversation

Use `--chat-id` to continue a previous chat:

```bash
lamb chat <assistant-id> --chat-id <chat-id> --message "Tell me more"
```

### Disable chat persistence

By default, chat history is saved on the server. To disable:

```bash
lamb chat <assistant-id> --message "Quick question" --no-persist
```

### Pipe mode

Pipe text from another command:

```bash
echo "Explain this code" | lamb chat <assistant-id>
cat essay.txt | lamb chat <assistant-id>
```
