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
| `figures.py` | The pictures of those passages, for an assistant that may receive them |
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

## Figures

An assistant reads the description of each figure in the passages it finds. It also receives the picture when `setups.default.library.retrieved_images` is true in the organization, the assistant has `capabilities.vision` and `capabilities.retrieved_images`, and the OpenAI connector answers. All of it is checked for every answer.

Each figure goes once, after the question, with the source and the description that its passage has. An answer takes up to 6 figures and 20 MB, those with a description first. A figure that a teacher left out of the document is not sent. If the model refuses the request, LAMB asks again without the figures. The pictures are not stored in the conversation, and later turns do not repeat them.

## Choosing the model

`setups.default.embeddings` in the organization's configuration, as `{"provider": "openai", "model": "text-embedding-3-small"}`. Without it LAMB uses OpenAI or Ollama, the first that the organization has enabled, with `text-embedding-3-small` or `nomic-embed-text`.

## Figures in an answer

The student chat and Creator's test chat ask for `linked_context` (`show_figures` in `run_lamb_assistant`). There, each described figure is a line such as `![A sand filter](figure:3fa9c21b77d0)` (`lamb/figure_links.py`). If the answer copies one, the message keeps where the figure is, and `GET .../chats/{chat}/figures/{code}` opens it for the person of that conversation. Every other reader gets `[Figure: A sand filter]`.
