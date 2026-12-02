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
When a test shows that a needed passage was not retrieved, the remedy is retrieval
reach, not another processor: find the passage's rank with lamb kb query KB_ID TEXT
--top-k 10, then raise the assistant's top-k (for example from 3 to 5) or fix the
source or its chunking, and rerun the same test. A processor change does not reach a
passage that ranks below the cutoff. Context-aware retrieval rewrites the query from
earlier turns, so it can help follow-up questions, not a first question, and it needs
the organization's small-fast model; the capability map says what it does in this
organization. It adds a query-rewriting step, latency and another possible failure:
compare the same follow-up scenarios with simpler retrieval before choosing it. These
are design alternatives only when reported by the installation capability map. Ask about material size, stability and follow-up needs;
do not create a KB merely because a user mentions a document.
