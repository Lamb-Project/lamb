# Opening a cited document

In the assistant form, **Let students open the cited documents** appears under Knowledge Bases when the assistant uses context-aware retrieval. It starts off. Enable it only if students may download the entire original file, including pages the assistant did not quote.

The system prompt decides whether the assistant cites its sources. To request links, ask the assistant to cite the documents it used and copy their links exactly from Available Sources. The assistant can still omit a citation.

In the activity chat and the teacher’s saved test chat in Creator, a file link works only for the reader of the conversation where the answer cited it. A PDF opens at the first page of the cited passage. Other files download. Turning the option off closes earlier links too. The file must still be in the Knowledge Base and its owner must still have access to the Library. Files already downloaded stay with the reader.

Web pages and videos keep their own addresses. This option applies to files found in the new Knowledge Bases. A document always included in the system prompt has no citation link. The dashboard, conversation exports, LEGATUS and external applications receive the citation text.

With lamb-cli, use `lamb assistant update ID --cited-documents` or `lamb assistant update ID --no-cited-documents`.
