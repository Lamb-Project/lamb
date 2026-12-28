# Follow-up questions and sources

- An assistant with Knowledge Bases rewrites a follow-up question, such as "And who built it?", before it searches. The organization's **Small Fast Model** does it. An organization without one now uses its default model. Before, the search ran with the follow-up as written and often found nothing useful.
- The rewriting only completes the question. It no longer adds keywords, which mixed the earlier topic into a new question and could lose the title of a figure.
- Each follow-up question in such an organization makes one more short call to the default model. To use a cheaper one, set a Small Fast Model.
- Citing the sources is decided in the assistant's instructions. The passages carry the document, the pages and the section, and nothing asks the assistant to name them. The LEGATUS guides now ask the teacher what students should see. The instructions can also say not to show the figures, and the assistant then keeps to it when a student asks for one.
- An assistant that receives the pictures of the passages no longer writes image links of its own, which showed nothing.
- An uploaded file has no link that a student can open. The assistant is now told so for each such source, and cites it by name and page. Before, it could give the file the address of a page mentioned in its text (#839).
