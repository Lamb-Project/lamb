<a id="overview"></a>

# Show me how to give an assistant my documents

The user performs these actions in their browser. Names, models and options vary by installation.

<a id="create-or-open-a-knowledge-base"></a>
## Create or open a Knowledge Base

1. Open **Sources of Knowledge**, then **Knowledge Bases**.
2. For an existing one, click its name. Otherwise click **Create Knowledge Base**, enter a name and description, and confirm.

A Knowledge Base marked **Old KB Server** takes no new documents. Copy it to a new one with the button on its page.

<a id="select-your-local-file"></a>
## Import your file into a Library

1. Open **Sources of Knowledge**, then **Libraries**. Open one of yours or click **New Library**.
2. Under **Upload file**, press the button to choose a file and select the document on your computer. Your browser names that button in its own language. LEGATUS cannot select a file on your computer. For a web page or a video use **Import URL / YouTube**. If the video gives no subtitles, upload its subtitle file (`.srt` or `.vtt`) here.
3. Check the name and click **Upload**.

<a id="correct-a-document"></a>
## Correct the document

An assistant does not see the pictures of a document. It reads a description in place of each one, usually its caption.

1. In the Library, click the title of the document.
2. Under **Correct this document**, change the title, the summary or the description of a figure. Leave a description empty if the figure does not matter. An assistant reads the summary next to the passages it finds. If your organization allows it, **Write a summary** asks a model for one. **Suggest a description** sends a figure to the model that your administrator chose and fills in its description. Read it next to the picture and correct it before you save.
3. Click **Save**. The Knowledge Bases that already use the document are updated by themselves.

To change the text of a document, correct your file, upload it as a new document and delete the earlier one.

<a id="start-ingestion"></a>
## Add it to the Knowledge Base

1. Go back to the Knowledge Base and click **Add documents**.
2. Choose the Library. Select the documents, or **All of them**.
3. Click **Add**. LAMB prepares the passages in the background.

<a id="check-processing"></a>
## Check the documents

Each document shows its status. Wait until it is ready. If it failed, the row gives the reason. Correct it before you choose **Retry**. An upload that ended does not prove that the document can be searched. Open **Passages** to read what an assistant can find.

<a id="verify-retrieval"></a>
## Try a question

1. In the Knowledge Base, open **Try a question**.
2. Ask about a fact that only your document contains, and click **Search**.
3. Read the passages and the document they come from. No passages, or an error, is not success: check the status of the documents. Tell LEGATUS what you see. It can read the same Knowledge Base when it knows which one you used.
