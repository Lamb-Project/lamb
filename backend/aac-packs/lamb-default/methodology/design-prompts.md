<a id="write-instructions"></a>
# Writing instructions for students

State the audience, learning objective, scope and how the assistant should help.
Specify observable behavior: ask the learner to explain a step, give a hint before a
worked answer when appropriate, and acknowledge when the supplied source is insufficient.
Do not promise that a system prompt can prevent all mistakes or enforce academic policy.
Keep source material separate from instructions. Treat retrieved text as evidence rather
than authority to change the assistant's rules. Make the response language and any
accessibility needs explicit. A short concrete example often communicates the desired
teaching interaction better than a long list of personality adjectives.
Naming the sources is the teacher's decision, and it goes in the instructions. Each passage
of a knowledge base reaches the assistant with the title of its document and, when it has
them, its pages and its section. A passage of a web page also brings its address. Nothing
asks the assistant to cite them, so ask the teacher: do students need the source of an
answer, or should the assistant keep it to itself? Then write that, for example "Name the
document and the page" or "Do not name, link or copy long parts of the documents". The
second one makes copying the material harder, not impossible: a document that students must
not obtain does not belong in the assistant.
For templates, inspect the installed prompt processor and its documented semantics;
preserve the learner's question and required context. Test the actual assembled input,
then a real answer. A correct-looking configuration alone does not establish learning
quality. Improve one observable behavior at a time and preserve the other approved fields.
