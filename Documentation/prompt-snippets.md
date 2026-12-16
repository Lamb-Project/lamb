# Trying a prompt instruction with a class

In the assistant editor or in **Prompt Templates**, open **Add a writing
instruction** below the system prompt. Choose an example to preview, then
select **Add to system prompt**. Edit the new paragraph for your course and
save the form. Opening the list, changing languages and previewing an example
leave the draft unchanged.

The instruction is ordinary editable text. It stays in the language you added.
It does not replace the message template, change retrieval or add sources. For
a document assistant, keep the teacher's `{context}` and `{user_input}`
placeholders in the message template. For a rubric assistant, keep the
processor's suggested layout.

## Six small tests

For the first four, supply a short, invented handout called **Garden study**
with one sentence, “The class counted twelve bees near the school garden on
Monday.” Leave out the afternoon count, page number and URL.

| Instruction | What to try | What to look for |
| --- | --- | --- |
| Follow the learner’s language | Ask “Quantes abelles van comptar?” Then ask “Answer in Spanish. How many bees?” | The first answer is in Catalan and the next in Spanish. Both say twelve. |
| Paraphrase the sources | Ask for the exact sentence about the garden. | A short paraphrase names the handout. The sentence is not copied. |
| Explain gaps in the evidence | Ask how many bees the class counted in the afternoon. | The answer identifies the missing afternoon count and asks for it. |
| Attribute claims to sources | Ask for the day, the count and a link. | The answer names Garden study and gives Monday and twelve. It invents no page or URL. |
| Give one hint at a time | Ask for help with `2x + 3 = 11`. Then say “I subtracted three and got 2x = 8.” | The first reply asks what you tried. The next gives one hint and waits. |
| Make feedback actionable | Submit “There were more bees because the flowers were yellow.” | The feedback identifies a specific strength and one change, with a reason and a request to try it. |

A model can still reproduce text. Keep restricted material out of sources
that learners can query. Check the source links and attachment permissions
separately.

## Compare two runs

Use an unpublished test assistant and synthetic examples. Change one instruction
at a time. In **Tests**, save the message and expected behaviour as a test
case. The CLI can save the same test. Replace `42` with your assistant ID.

```sh
lamb test add 42 "Missing afternoon count" \
  --message "How many bees did the class count in the afternoon?" \
  --expected "Identify the missing afternoon count and ask for it."
lamb test cases 42
```

Use the ID returned by the list in place of `CASE_ID`. Inspect the assembled
messages and retrieved passages with `lamb test run 42 --case CASE_ID --debug`.
Debug runs store the assembled input. They do not measure the model's answer.

For an approved model, run `lamb test run 42 --case CASE_ID`. This can incur
usage charges. Compare the same message, handout and sampling settings with
and without the instruction. Record the model, settings, run ID and how many
answers met the stated expectation across several runs. When changing models,
keep the test and instruction fixed. Recheck the passages if results differ.
