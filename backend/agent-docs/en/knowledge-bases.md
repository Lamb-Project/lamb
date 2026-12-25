<a id="overview"></a>
# Libraries and Knowledge Bases

A **Library** keeps your documents. A **Knowledge Base** prepares documents of your Libraries so that an assistant can search them. For the steps on screen read `lamb docs read ui-knowledge-bases`.

<a id="what-is-rag"></a>
## What is RAG?

Retrieval-Augmented Generation (RAG) makes your assistant answer with your own documents. When a student asks a question:
1. LAMB searches the Knowledge Base for the passages that fit the question
2. It puts those passages in the prompt
3. The model writes an answer from them

Without RAG the assistant answers from what its model learned in training, which may be outdated or wrong for your course.

<a id="creating-a-knowledge-base"></a>
## Creating a Knowledge Base

Open **Sources of Knowledge > Knowledge Bases > Create Knowledge Base** and give it a name. Then add documents from a Library.

<a id="adding-documents"></a>
## Adding Documents

1. Import the documents into a Library: **Sources of Knowledge > Libraries**, open or create one, and use **Upload file** or **Import URL / YouTube**. LAMB converts each document to text. A scanned PDF without text, a damaged file or a file with a password fails with the reason.
2. Open the Knowledge Base and choose **Add documents**. Pick the Library and the documents.
3. LAMB divides each document into passages. A document is ready when its status says so. **Passages** shows what an assistant can find in it.

The same document can be in several Knowledge Bases. Removing it from one leaves it in its Library. Deleting it from the Library removes it from every Knowledge Base, and LAMB shows which ones before you confirm.

**Try a question** shows the passages that an assistant would receive. Use it before connecting the assistant.

A Knowledge Base marked **Old KB Server** comes from an earlier LAMB. It can be read, asked, shared and deleted. Nothing can be added to it. Its page has a button that copies it to a new one.

<a id="connecting-a-kb-to-an-assistant"></a>
## Connecting a KB to an Assistant

1. Edit your assistant
2. Set RAG Processor to **Context Aware Rag**
3. Set **RAG Top K** (1-10, default 3), the number of passages for each question
4. Check the Knowledge Bases to connect
5. Keep `{context}` and `{user_input}` in the Prompt Template

**Critical:** without `{context}` the passages have nowhere to go and the assistant ignores your documents.

An assistant that uses a Knowledge Base of the old KB Server, a single file, or the Simple Rag or Hierarchical Rag processor keeps answering. Its settings cannot be saved with that material. In **Properties**, its owner can copy the material to a new Knowledge Base, try it and change the same assistant. Its links and chats stay, and it can go back.

<a id="sharing-knowledge-bases"></a>
## Sharing Knowledge Bases

**Share with organization** lets colleagues connect it to their assistants. They cannot change its content.

<a id="common-issues"></a>
## Common Issues

- **Empty context in a bypass test**: no document is ready, another Knowledge Base is connected, or the prompt template lacks `{context}`
- **The passage you expect is missing**: use **Try a question** and look at how far down it appears. Raise RAG Top K, or import a cleaner version of the document
- **No passages found**: the Knowledge Base has no documents, or they are still being prepared
- **A document failed**: its row gives the reason. After correcting it, use **Retry**
