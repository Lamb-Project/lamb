# Follow-up questions and sources

- An assistant with Knowledge Bases rewrites a follow-up question, such as "And who built it?", before it searches. The organization's **Small Fast Model** does it. An organization without one now uses its default model. Before, the search ran with the follow-up as written and often found nothing useful.
- Each follow-up question in such an organization makes one more short call to the default model. To use a cheaper one, set a Small Fast Model.
- Citing the sources is decided in the assistant's instructions. The passages carry the document, the pages and the section, and nothing asks the assistant to name them. The LEGATUS guides now ask the teacher what students should see. The instructions can also say not to show the figures.
