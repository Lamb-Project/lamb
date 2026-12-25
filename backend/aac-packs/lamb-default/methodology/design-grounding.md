<a id="choose-grounding"></a>
# Choosing grounding

Begin with the material and the learning task. If students need general practice and no
specific source governs the answers, a design without external grounding may suffice.
When answers must come from course documents, use a knowledge base with documents of a
library, also for a single document. A short text that never changes can go in the
instructions of the assistant instead, where the model always sees it whole. The educator
uploads local files in the library. Retrieval can omit relevant passages; design questions that
test coverage and inspect assembled context before trusting answers.
When a question fails because the passage it needs was not retrieved (a debug run shows
which chunks came back), the remedy is retrieval reach, not another processor: raise top-k,
for example from 3 to 5, or fix the source or how it was split into chunks, then rerun the
same test. A larger top-k adds text to every answer, so check the rerun before calling it
fixed. Context-aware retrieval rewrites the query from earlier turns. It helps only
follow-up questions that depend on those turns, and only when the organization has a
small fast model: without one it searches with the last message. The rewriting adds
latency and another possible failure, so test follow-up questions too. Ask about material
size, stability and follow-up needs; do not create a knowledge base merely because a user
mentions a document.
