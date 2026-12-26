<a id="overview"></a>

# Show me how to configure an assistant and its documents

Screenshots show an English dev UI with synthetic examples, captured 13 September 2026 for the 0.7 tutorial. The old v0.6 header may still be visible. Names, IDs, available models and plugins vary by installation. The user performs these actions in their browser.

<a id="create-or-edit"></a>
## Create or edit

Open **Learning Assistants** and **Create Assistant**, or open an existing assistant and its **Edit** tab. Enter **Assistant Name**, **Description** and **System Prompt**. Choose from the **Language Model (LLM)** options provided by your organization. Review **Prompt Template** as well: it determines how the question and document context reach the model. Scroll to **Save** to persist changes, then reopen **Properties** to check them.

![Assistant creation form with prompts and configuration controls](/agent-docs/img/en/assistant-create.png)

[Open full-size screenshot](/agent-docs/img/en/assistant-create.png)

<a id="without-documents"></a>
## Without documents

Choose **No Rag** in **RAG Processor**. A straightforward prompt template is `{user_input}`. Save, then test the behavior in the assistant's chat.

<a id="use-an-existing-knowledge-base"></a>
## Use an existing knowledge base

Choose **Context Aware Rag** in **RAG Processor**. Select the intended knowledge base in the revealed selector and review **RAG Top K**. First check that its documents are ready and try a question in it. Use a prompt template containing both `{context}` and `{user_input}`, for example:

```
Context: {context}
Question: {user_input}
```

Save and verify the selected source in **Properties**. If the selection does not appear, report the actual interface state rather than guessing a KB ID.

![Context Aware Rag with knowledge-base selection](/agent-docs/img/en/assistant-context.png)

[Open full-size screenshot](/agent-docs/img/en/assistant-context.png)

<a id="use-a-single-local-file"></a>
## Use a single local file

An assistant can always have one document of a Library. It receives the whole text with every question.

1. In the assistant form, find **Document it always has** and press **Choose a document**.
2. Choose the **Library** and then the **Document**. If the file is not in LAMB yet, use **Or upload a new one to this library**.
3. Wait until the form shows the number of characters. Press **Save**.

The prompt template needs no `{context}` for it. Open **Try an example** to see where the document goes. For a long document, or for many, use a Knowledge Base: the guide `ui-knowledge-bases` has the steps. An assistant can use both. An assistant that already uses **Single File Rag** keeps answering. To change it, its owner first copies the file to a new Knowledge Base in **Properties**.

<a id="view-and-explain-saved-properties"></a>
## View and explain saved properties

Open the assistant's **Properties** tab. Review its description, model, prompts and connected knowledge. Ask LAMB LEGATUS to explain those saved settings; it should distinguish actual settings from suggestions.

![Saved assistant Properties tab](/agent-docs/img/en/assistant-properties.png)

[Open full-size screenshot](/agent-docs/img/en/assistant-properties.png)
