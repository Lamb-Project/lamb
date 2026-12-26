### Descriptions of the figures in a document (#662)

An assistant does not see the figures of a Library document. It reads a description of each one, and the caption of the document often says little more than "Figure 3".

An organization administrator can now choose a model that sees pictures (**Settings > Knowledge Base > Descriptions of the figures**). LAMB tries it before saving it. A teacher who opens **Correct this document** can then ask for a description of one figure, or of all those on the page. The model receives the figure, its caption and the text around it. The teacher reads the suggestion next to the picture, corrects it and saves it. Nothing changes until then. `lamb-cli` and LEGATUS can do the same (`library describe-figure`, then `library update-item`).

No model is chosen by default, also in a new organization, and importing a document never sends a figure. The import option `image_descriptions` is gone. It sent every figure to OpenAI, always to the same model, and an assistant never read the answers. The key `openai_vision` of the Library settings is no longer used.

A description can now have 1,000 characters.
