# My files

In Creator, open **Sources of Knowledge** and select **My files**. Search by name or filter by file type. Use **View** to open an image or read a document as plain text. The text preview stops at 128 KiB. **Download** saves the full original.

The list includes your TXT, Markdown and JSON documents, uploaded images and the images generated under your account in the `img` directory. Supported image types are PNG, JPEG, GIF and WebP. Knowledge base documents and student submissions have their own storage and controls.

**Delete** permanently removes one file. It requires confirmation. Links already sent in chats or published elsewhere can stop working. An assistant that uses a document or directly links to the file blocks deletion. Remove that reference first. The list does not disclose other users' assistants. Uploading a document again under its existing name still replaces its content.

If a file changes after the list loads, Creator refreshes the list. Review the current version before trying again.

## API compatibility

- The existing `GET /creator/files/list` endpoint still supplies the document selector. The new `GET /creator/files/manage` endpoint returns each supported file with its relative path, version, byte size, last modification time, type and usage flag.
- `GET /creator/files/content/{path}` returns an attachment. Pass `preview=true` to get a bounded plain-text preview or the original image, and `version` to reject a stale selection. A truncated text preview has the response header `X-Preview-Truncated: true`.
- `DELETE /creator/files/delete/{path}` accepts an `If-Match` version. A reference found at deletion time returns HTTP 409. A changed version returns HTTP 412. Older clients without a version still get the ownership and usage checks.
- All three management operations require the current Creator's authorization. Existing generated image links under `/static/public/{id}/img/` retain their existing visibility. Removing an image cannot retract copies already downloaded.
