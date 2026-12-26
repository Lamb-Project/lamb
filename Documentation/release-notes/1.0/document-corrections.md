### Correct an imported document (#660)

A teacher can correct the title of a document in a Library and the description of each of its figures. An assistant does not see the figures: it reads these descriptions in their place. An empty description leaves the figure out. The original file and the converted text do not change.

The Knowledge Bases that use the document are updated by themselves. The earlier passages answer until the new ones are ready.

It works in the details of the document, in `lamb-cli` (`library figures`, `library update-item`) and in LEGATUS, which asks for approval.
