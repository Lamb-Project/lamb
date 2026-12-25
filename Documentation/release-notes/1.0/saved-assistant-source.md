### Change the source of a saved assistant

A Creator can now add, change or remove the source of an assistant that is already saved: a file, Knowledge Bases or a rubric. The assistant keeps its ID, name, shares, publication and course activities.

LAMB replaces the prompt template only when nobody has written one. A teacher's own template stays. If it has no `{context}`, the editor says so and offers to add it. Going back to the saved source before saving brings back the saved choices.

Saving in the editor also keeps the creator ID at the start of the stored name. Since April, saving removed it. Withdrawing and publishing again then changed the connection key and broke older course links.

### What to do in Moodle after publishing

The page of a published assistant now explains how to add it to a course: add a LAMB activity in Moodle, open it as a teacher, choose the chat activity and select the assistant.

The older connection details (tool URL and consumer key) appear only for an assistant that a course link made the earlier way has opened. Those links keep working. `GET /creator/assistant/get_assistant/{id}` reports this as `older_lti_link`.
