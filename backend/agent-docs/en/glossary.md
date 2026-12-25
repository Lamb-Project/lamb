<a id="overview"></a>
# LAMB terminology

Use these definitions to understand the documentation. For exact labels in your interface language, consult the session glossary.

<a id="glossary"></a>
## Glossary

| Term | Definition |
|------|-----------|
| **Assistant** | An AI-powered learning tool with a defined personality, knowledge source, and behavior |
| **System Prompt** | Instructions that define how the assistant behaves and responds |
| **Prompt Template** | Template that assembles the system prompt, retrieved context, and student question into the final prompt sent to the AI model. Must contain `{context}` and `{user_input}` placeholders when using RAG. |
| **Knowledge Base (KB)** | Documents of your Libraries, prepared so that an assistant can search them |
| **Library** | Your documents, converted to text once and used by one or more Knowledge Bases |
| **RAG** | Retrieval-Augmented Generation — retrieves relevant document chunks to ground AI responses in your content |
| **RAG Processor** | How the assistant gets its material: No Rag, Context Aware Rag (Knowledge Bases) or Rubric Rag (evaluation). Simple Rag, Hierarchical Rag and Single File Rag stay only in assistants of an earlier LAMB |
| **RAG Top K** | Number of document chunks retrieved per query (1-10, default 3) |
| **Connector** | AI provider: OpenAI, Ollama, or Bypass (debug) |
| **LLM** | Large Language Model — the AI model generating responses (e.g., GPT-4o, GPT-4o-mini) |
| **Bypass / Debug Mode** | Shows what the model would receive without calling it. Zero cost. Essential for verifying RAG pipelines. |
| **LTI** | Learning Tools Interoperability — standard for integrating LAMB with LMS platforms (Moodle, Canvas) |
| **Publishing** | Making an assistant available to students via the LMS |
| **Rubric** | Structured evaluation framework with criteria and performance levels, used by EvaluAItor |
| **EvaluAItor** | LAMB's rubric-based evaluation system |
| **Organization** | Tenant boundary isolating users, assistants, KBs, and LLM configuration |
| **Prompt Processor** | Plugin that transforms messages before they reach the LLM (e.g., simple_augment) |
