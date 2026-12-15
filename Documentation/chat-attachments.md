# Attachments in LAMB 0.9

## For teachers

In a Creator chat, choose **Attach files** or drop files on that button. Choose up to five files and type your question. Before sending, check whether you can share the content with the model used by the assistant. Submitted work and filenames may identify a student.

Creator uses these files for **one question**. LAMB saves the question and reply in the normal chat history. The reply may quote the document or repeat its filename. The temporary source file and its extracted text are discarded after processing. Attach a file again to ask another question about it. Starting a new chat or opening an earlier chat clears the selection.

A student who uploads a file in a course activity has a different experience. LAMB keeps the file with the activity conversation so the student can refer to it in later turns. An instructor with access to that conversation can review the file. The activity's own notice and identity settings apply.

## Supported material

- Use PDF with selectable text, Word DOCX, UTF-8 TXT, CSV, Markdown or JSON. Scans need a text layer. LAMB does not run OCR.
- For an assistant with image input enabled, choose a PNG, JPEG, GIF or WebP picture. The selected model must accept pictures.
- A Creator document may contain up to 100,000 extracted characters. If it is longer, send an excerpt. In student chat a long document is marked as an excerpt.
- The combined upload limit is 25 MiB per Creator question or 25 MiB per student conversation. A student conversation can contain up to 20 files. The size displayed by the chat is the effective per-file limit.

## For administrators and authors

An organization administrator can enable **temporary attachments in Creator chat** separately from student uploads. Both start off. The organization may set its own per-file limit or inherit the site default of 2 MiB. The system administrator can change the default and set a separate ceiling for all organizations, up to 50 MiB.

In the assistant editor, turn on **Advanced Mode** to set a smaller file limit. Leave the field empty to inherit. The effective limit is the smallest of the site ceiling, organization limit, assistant limit and chat limit. A saved larger preference cannot override a new lower limit. The chat uses the assistant's organization.

## Creator API

Use the usual Creator authorization header and the assistant's numeric ID. Access follows the same rules as Creator chat.

1. Read `GET /creator/assistant/{id}/chat/attachments` to check `enabled`, `pictures`, `limit_bytes`, `max_bytes`, `max_files` and `text_limit`.
2. Send `POST /creator/assistant/{id}/chat/completions` as multipart form data. Supply a single `payload` string containing the standard JSON request, followed by one or more binary parts named `files`. The last message must be a nonempty user question in plain text. The JSON part may occupy up to 1 MiB. Send a content length for the request.
3. Without files, keep using the ordinary JSON request. An existing `chat_id` must belong to both the user and the selected assistant. A single follow-up message can use the stored history.

```sh
curl -H "Authorization: Bearer $CREATOR_TOKEN" \
  -F 'payload={"messages":[{"role":"user","content":"Compare the two examples."}],"stream":false}' \
  -F 'files=@first.md' -F 'files=@second.pdf' \
  "$LAMB_URL/creator/assistant/$ASSISTANT_ID/chat/completions"
```

Upload errors include a machine-readable `detail.code` such as `tooLarge`, `noPictures`, `noText` or `uploadsOff`. Correct the selection before retrying. The backend checks the limits before parsing and again after extraction. A rejected upload creates no question in chat history.

## Document processing

Each PDF or DOCX is read locally in a separate Python process. The child receives the document bytes and runs without the application’s credentials. It stops after 15 seconds. The Linux server also enforces 10 CPU seconds and a 512 MiB address space limit per child. A backend process runs at most two of these readers at a time. If reading fails, try a smaller document or a plain text excerpt. The reader does not send files to an external conversion service.

## Configuration fields

The optional assistant metadata field `attachment_limit_bytes` is a positive integer in bytes. Organization media settings use `creator_uploads_enabled`, `uploads_enabled` for students and `upload_limit_bytes` for both. The site uses `upload_limit_bytes` for the default and `max_upload_bytes` for its ceiling.
