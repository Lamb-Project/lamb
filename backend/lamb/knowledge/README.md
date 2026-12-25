# Knowledge Bases

A Knowledge Base holds passages of Library documents with their embeddings, and finds those closest to a question. It runs inside LAMB and needs the Library. The Library **imports** documents. A Knowledge Base **ingests** them.

Knowledge Bases on the old KB Server still work for the assistants that use them. `kb_registry.engine` tells them apart: `lamb` for these, `kb_server` for the old ones.

## Who does what

| Part | Work |
|---|---|
| `creator_interface/knowledge_router.py` | Routes under `/creator/knowledgebases`. Checks access |
| `creator_interface/legacy_knowledge.py` | Reads, asks and deletes the ones on the old KB Server. LAMB 1.2 removes it |
| `operations.py` | What can be done with a Knowledge Base. It trusts its caller |
| `chunking.py` | Cuts markdown into passages |
| `embeddings.py` | Calls the organization's provider |
| `worker.py` | Prepares queued documents, in the LAMB worker that owns the Library queue |
| `search.py` | Finds passages |
| `completion.py` | What `context_aware_rag` gives to the assistant |
| `access.py` | Which Libraries a Knowledge Base may answer from |

## Rules

- **The document is the Library's.** Deleting it there removes its passages from every Knowledge Base in the same transaction. Removing it from a Knowledge Base leaves the Library alone.
- **The owner must be able to open the Library.** If a Library stops being shared with the owner of the Knowledge Base, its passages stop answering at the next question.
- **All or nothing.** A document appears in the search when all its passages and vectors are stored.
- **One model for each Knowledge Base.** It is taken from the organization when the Knowledge Base is created or rebuilt. A rebuild prepares every document again and replaces the old passages only when it is complete.
- **Keys stay with the organization.** They are read for each call and never stored here.
- **A failed search is not an empty one.** The assistant is told that the documents could not be searched.

## Passages

A passage starts at a heading or a paragraph and knows its headings and physical pages. Nothing is left out. Rows of a table are never cut, and each part of a long table repeats the header. The default size is 1,200 bytes and the limit 1,400, so a passage with its headings fits a model that reads 2,048 tokens. The model also reads the title and headings of each passage.

## Search

Vectors are kept in the Library's SQLite file, one block for each document. The search compares all of them, so it is exact and a new document needs no index. With 50,000 passages of 1,536 numbers it took about 70 ms on a laptop, without the call to the provider.

## Choosing the model

`setups.default.embeddings` in the organization's configuration, as `{"provider": "openai", "model": "text-embedding-3-small"}`. Without it LAMB uses OpenAI or Ollama, the first that the organization has enabled, with `text-embedding-3-small` or `nomic-embed-text`.
