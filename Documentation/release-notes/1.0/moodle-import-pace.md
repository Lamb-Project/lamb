# Moodle batches and the Library import limit

A Library accepts 10 documents a minute from each person, and 100 an hour in each organization. A Moodle batch can be larger. It now waits when the limit ends within 90 seconds, and continues with the same document. When the wait is longer, the batch stops, says when it can go on, and keeps its approval. Before, each remaining document was sent and recorded as failed.
