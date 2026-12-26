### A document that an assistant always has (#663, #664)

An assistant can have one document of a Library. LAMB sends its whole text with every question, alone or together with Knowledge Bases that are searched. A rubric assistant can have one too. In a document with pages, such as a PDF, the text says where each page starts, so the assistant can cite the page. The text goes in the system prompt and stays the same during a conversation. If the teacher chooses another document, or none, new conversations use that choice and a saved one keeps the document it started with, word for word, even if somebody corrects it in the Library later. If that document is deleted or no longer shared, the saved conversation stops and asks for a new one.

A teacher chooses the document in the assistant form, with `lamb-cli` (`--fixed-document`, `--no-fixed-document`) or with LEGATUS. The form says when a document is still being imported, has no text, is too long or cannot be opened. If a document stops being available, the assistant says so and does not answer without it.

The confirmation for deleting a document or a Library now also names the assistants that would stop answering.

**Try an example**, in the assistant form, shows what the model receives for a sample question: the teacher's text, the document, the passages and the question, each with its name and colour. It sends nothing to a model (#217).

See [A document that an assistant always has](../../fixed-document.md).
