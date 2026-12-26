### Figures in the chat (#652)

An assistant that searches a Knowledge Base can show a figure of the course documents in its answer. It receives a short link for each figure of the passages it finds, and copies one when seeing it helps. The student then sees the picture with the title and page of its document. A teacher who tries the assistant in Creator sees it too. This does not depend on whether the model can see pictures: it reads the descriptions. Only a figure with a description can be shown.

The link gives no access. A figure opens only inside the conversation whose answer shows it, for the student or teacher of that conversation. It stops opening when the document is deleted, its Library is no longer shared with the owner of the Knowledge Base, or a teacher leaves the figure out. The answer then keeps the description.

Conversations store where the figure is, never the picture. The teacher's dashboard and the exported conversations show the description. Creator receives the links when a request has `show_figures: true` and its chat is saved, and reads them with `GET /creator/chats/{chat_id}?figures=true`. The command line, LEGATUS, Team test chats and external applications receive the description.

The student chat now shows the name of an assistant without the number of the teacher's account in front of it. Two assistants of one activity with the same name keep the number.
