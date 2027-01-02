# A document that an assistant always has

An assistant can have one document of a Library. LAMB sends its whole text to the model with every question. In a document with pages, such as a PDF, the text says where each page starts, and the assistant can cite the page. Use it for one document that every answer needs, such as a syllabus, an assignment or the rules of a course.

Use Knowledge Bases for long documents, or for many. LAMB searches them and sends only the passages that it finds. An assistant can have both. The search leaves out passages of the document that it already has. A rubric assistant can have a document too.

## In the assistant form

1. Under **Document it always has**, press **Choose a document**.
2. Choose the Library and the document, or upload a new file to a Library of yours.
3. Wait until the form shows the number of characters, and save.

**Try an example** shows what the model receives for a sample question. It sends nothing to a model and changes nothing.

## What to know

- The document must be ready and have at most 300,000 characters. The context of the model may allow less. For an Ollama model LAMB checks the context that the organization has set for it.
- LAMB reads the document again for every answer, with the access of the owner of the assistant. If it was deleted, or its Library is no longer shared with the owner, the assistant answers with an error and no model is called. The form and Properties say why.
- Everybody who can use the assistant can receive the content of the document in its answers, even if its Library is private.
- The model reads figure descriptions. If the organization allows it, enable **Vision** and **Send document figures to the model** to send the pictures too. A compatible OpenAI model receives up to six pictures per question, up to 20 MiB in total, shared with retrieved passages. Each picture adds to the cost.
- In Creator test chat and student chat, the assistant can show a described figure by copying its link. Tell it in the instructions when to do this. The link opens only in that conversation and grants no access to the original document. Removing the figure in the Library also stops earlier links from opening.
- Corrected descriptions apply to new conversations. Conversations started before figure support keep their original text.
- To use a corrected file, import it and choose it in the assistant.

## With the API and lamb-cli

The document is `metadata.fixed_document`, with the ID of the Library item. An update that does not mention it keeps it, and `null` takes it out.

```bash
lamb library items LIBRARY_ID
lamb assistant update ASSISTANT_ID --fixed-document ITEM_ID
lamb assistant update ASSISTANT_ID --vision --retrieved-images
lamb assistant update ASSISTANT_ID --no-fixed-document
```

`GET /creator/assistant/fixed-document?item_id=ITEM_ID` returns its title, its Library, its length, the limit and, if it cannot be used, `problem`: `missing`, `processing`, `failed`, `empty` or `too_long`. A completion that cannot read the document returns HTTP 422 with the code `required_source_unavailable` and `param` set to `fixed_document`.

## Assistants with Single File RAG

An assistant made with Single File RAG in an earlier LAMB keeps answering from its file. It cannot be edited until its owner copies the file to a new Knowledge Base, in **Properties**. Its originals are in the `creator_sources` directory under `LAMB_DB_PATH`. Keep that directory in backups, alongside the database.
