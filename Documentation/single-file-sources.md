# Give an assistant one reference file

Choose **Single File RAG** when creating the assistant, or later when editing it. Use a prompt template with `{context}` for the source and `{user_input}` for the question. Select a file you own, save the assistant and verify a question against the source before publishing.

- For text, use TXT, Markdown or JSON. For a PDF, check that the text can be selected. A DOCX can also contain paragraphs and tables.
- To use a diagram or other picture, enable image input for a model that supports it. Choose PNG, JPEG, GIF or WebP. The reference goes to the model as a picture with the question. A student can add another picture if the activity allows uploads.
- The model receives the reference on every question. Use only material the model and every intended audience may receive. Even when the original file is private, answers can reproduce its contents.

Open **Sources of Knowledge → My files** to check extracted text or view a picture, download the original or delete an unused reference. To replace a PDF or picture, upload the replacement under another name and select it in the assistant. After saving, a new question uses the new source. You can delete the earlier copy when no assistant uses it.

## Limits

PDF and Word text is extracted locally once during upload. A scan without readable text needs a separate OCR step before upload. For figures in a PDF, provide the figure as a picture to an assistant with vision or add a text description to the document. The text reader does not interpret figures.

Binary references follow the organization’s file size setting. A document can contain up to 100,000 extracted characters. The model's own context length may require a shorter document. Pictures can contain up to 25 megapixels. The editor rejects broken files, documents without readable text and duplicate names. A missing source stops the request.

## Operations

Upload through the authenticated `POST /creator/files/upload` endpoint as the multipart field `file`. Use the returned `path` as `metadata.file_path`. Private references use `{owner_id}/sources/{filename}`. The private content endpoint checks ownership. No public image URL is generated for a reference.

Include the `creator_sources` directory under `LAMB_DB_PATH` in backups, alongside the database. It holds each original binary file, its checksum and any extracted text. The application opens the assistant owner’s source even when another person uses the assistant. Generated images and existing text uploads keep their previous locations and access rules.
