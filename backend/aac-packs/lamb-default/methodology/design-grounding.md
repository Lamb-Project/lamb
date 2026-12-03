<a id="choose-grounding"></a>
# Choosing grounding

Begin with the material and the learning task. If students need general practice and no
specific source governs the answers, a design without external grounding may suffice.
For one short, stable document that comfortably fits the model context, single-file
grounding is often simpler to inspect and maintain than a searchable collection.
The educator must select and upload the file through the UI in frontend liteshell.
For multiple documents, changing materials or content too large to include whole,
consider a knowledge base. Retrieval can omit relevant passages; design questions that
test coverage and inspect assembled context before trusting answers.
When a question fails because the passage it needs was not retrieved (a debug run shows
which chunks came back), the remedy is retrieval reach, not another processor: raise top-k,
for example from 3 to 5, or fix the source or how it was split into chunks, then rerun the
same test. A larger top-k adds text to every answer, so check the rerun before calling it
fixed. Context-aware retrieval rewrites the query from earlier turns. It helps only
follow-up questions that depend on those turns, and only when the organization has a
small fast model: without one it searches with the last message, as simple retrieval
does. It adds a query-rewriting step, latency and another possible failure. Compare the
same follow-up scenarios with simpler retrieval before choosing it. These are design
alternatives only when reported by the installation capability map. Ask about material
size, stability and follow-up needs; do not create a KB merely because a user mentions
a document.
