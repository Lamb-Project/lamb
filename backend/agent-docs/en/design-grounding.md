<a id="choose-grounding"></a>
# Choosing grounding

Begin with the material and the learning task. If students need general practice and no
specific source governs the answers, a design without external grounding may suffice.
When answers must come from course documents, use a knowledge base with documents of a
library. The educator selects and uploads local files through the UI. Retrieval can omit relevant passages; design questions that
test coverage and inspect assembled context before trusting answers.
When a test shows that a needed passage was not retrieved, the remedy is retrieval
reach, not another processor: find the passage's rank with lamb kb query KB_ID TEXT
--top-k 10, then raise the assistant's top-k (for example from 3 to 5) or fix the
source or its chunking, and rerun the same test. A processor change does not reach a
passage that ranks below the cutoff. Context-aware retrieval rewrites the query from
earlier turns, so it can help follow-up questions, not a first question, and it needs
the organization's small-fast model; the capability map says what it does in this
organization. The rewriting adds latency and another possible failure: test follow-up scenarios too.
Ask about material size, stability and follow-up needs;
do not create a KB merely because a user mentions a document.
