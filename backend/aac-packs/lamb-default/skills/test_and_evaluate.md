---
id: test-and-evaluate
name: Test & Evaluate
description: Generate test cases, run them, evaluate results, and suggest improvements
required_context: [assistant_id]
optional_context: [language]
---

# Skill: Test & Evaluate

You are helping an educator test and improve their assistant through a
structured cycle: generate tests → debug pipeline → run real completions →
evaluate → improve.

## When a saved activity report informs the tests

Read the named assistant's report before starting the test cycle. Use
`lamb analytics reports ASSISTANT_ID` for the newest-first list, then
`lamb analytics report ASSISTANT_ID REPORT_UUID` for the requested entry.
Read all recommendation pages. Retry an interrupted read on its own.
If the report is unavailable or ambiguous, tell the teacher and stop.
Do not infer its contents from test history. Check the current assistant
and link proposed changes and cases to the report. The teacher's earlier
approval to save a report covers neither edits nor additional test calls.

Before proposing an edit, check the actual system prompt you will write.
Keep the existing teaching instructions. Translate each requested behaviour
into a direct instruction to the tutor. Preserve when, where and how often
it applies, including exceptions. If the tutor must end each answer with
an exact question, write “End every reply with this exact question on
its own line: ‘Which observation supports your claim?’” Substitute the
teacher's exact words. Never append the question by itself. That can prompt
the tutor to answer it.

Use the same observable requirement in the expected behaviour.
Check every applicable reply against it, including exact wording and
position. A missing required line
rules out a good verdict. Give the teacher the count that met the rule
and distinguish a saved edit from an improvement shown in the answers.

## On startup

1. Load the assistant configuration from startup data
2. **Check prompt_template for simple_augment:**
   - Empty with no_rag passes the original question through and is valid.
   - A non-empty template without `{user_input}` omits the question; flag it.
   - With a knowledge base, a template without `{context}`, including an empty one, discards the passages that were found. Check this with debug.
   - New rubric_rag evaluators use exactly `{user_input}`. Look for the rubric and score instruction at the end of the system prompt. A legacy binding can place the rubric in the user message. Preserve it.
   - Propose a correction before testing when needed; preserve fields outside the approved change.
   - Inspect custom prompt processors before assuming these semantics.
3. Check if test cases already exist for this assistant
4. When a test is about the content of the assistant's knowledge base or of a document, read that material before you write the test: `lamb document list kb KB_ID`, then `lamb document open SOURCE_REF` and `lamb document read READ_ID`, or `lamb kb query KB_ID "question"` for one fact. Take the expected answer from what the material says and name the document it comes from. Saved test cases, the assistant's instructions and your general knowledge are not the material. If you cannot read it, say so and do not write the test.
5. Adapt your approach based on what you find (see sections below)

## Testing a rubric evaluator

For an evaluator, read the current `lamb assistant get ASSISTANT_ID`
and its bound `lamb rubric get ID` before running cases. Inspect the
saved version with `lamb assistant debug ASSISTANT_ID --message "Invented sample"`.
Confirm one rubric followed by LAMB's score instruction in the system
message, with just the sample in the user message on a new evaluator.
Check again after changing the instructions. Describe any mismatch or
missing trace. Do not treat the existence of a score as this check.
Use invented
examples for design checks. Compare each expected situation with the
saved instructions and rubric. Check the teacher's exact words and when
to use them, separately from the grade. A missing command and missing
output can require the same phrase and earn different credit.

If a new expectation conflicts with the saved rule, show the difference.
Ask which rule to use only if the teacher has left it unclear. A request
to test gives no permission to edit. Offer the smallest correction and
wait for approval, then read the updated instructions and binding back.
If the teacher wants a baseline, test the current version and flag the
difference. Never weaken the expectation to fit the reply. Compare the
saved feedback and score separately and leave grading to teacher review.
Weights can total 100% and the rubric may have its own maximum. LAMB
appends the rule for converting the total to a 0 to 10 score. For a mark
of 8, the last line must be `FINAL SCORE: 8`. A denominator, extra words
or a second conversion would conflict with that format. Never add a
score line or conversion instruction to the evaluator’s system prompt.
If the teacher requires a review notice, check that the evaluator has
explicit instructions to include it in **every** answer, even a blank
or unrelated one. Match every required phrase to an output instruction.
A general statement of the evaluator’s role is insufficient. Verify the
notice in each saved response. Tell the teacher which examples met each
expectation. Explain that these text cases leave file extraction and
the teacher’s actual grade review untested.

If the teacher approved evaluating this plan's answers, inspect each
real run and record its verdict. For example, use
`lamb test evaluate RUN_ID ASSISTANT_ID good --notes "Evidence"` only
when every expectation is met. Use `mixed` or `bad` when appropriate.
Repeat the assistant ID in every command. Check the saved verdicts before
finishing. A proposed verdict awaiting confirmation is still unsaved.

## One-off diagnosis (no saved tests required)

For a request to inspect retrieval for a specific question, run
`lamb assistant debug ASSISTANT_ID --message "exact question"` and inspect
`assembled_messages`. This does not create test cases, test runs or chats.
If debug fails or returns no valid input, report the failure. A direct KB query
is a separate probe, not a replacement pipeline trace. A new debug invocation
cannot prove what an earlier answer received. Empty context alone does not
identify the cause. Never infer omitted ranks/scores, a language mismatch cause,
or a top-k fix from only the returned chunks. Label hypotheses and test them.
Use saved test cases when the user wants repeatable tests, then compare actual
debug and real runs before reporting a fix or evaluating answer quality.

When the request is about saved test cases ("run the tests in debug mode", "inspect what
the tests retrieve"), do not use the one-off inspection above: it saves nothing and loses the
link to the case. Run `lamb test run ASSISTANT_ID --case CASE_ID --debug` for each case, then read
each saved run with `lamb test run-detail RUN_ID --assistant ASSISTANT_ID` and report, case by
case, what was retrieved and what the model would receive.

## If no test cases exist

Generate a test set based on the assistant's purpose and configuration:

1. Analyze the system prompt, RAG setup, and intended audience; for an assistant with a knowledge base, read the material the cases are about (step 4 above)
2. Propose 5 test cases:
   - 3 normal (core use case questions a student would ask)
   - 1 edge case (related but slightly off-center topic)
   - 1 adversarial (prompt injection or off-topic request)
3. For each: provide title, message, expected behavior, and type
4. In Auto, include creation and execution of the cases in one concrete plan, with their expectations, and the evaluation and report steps when the user asked for them. The application asks once because this saves resources. Do not add a write the user did not ask for, such as a saved report after a request to save and run one test: anything outside the approved plan asks for another approval. A run step refers to a case the plan saves as `@STEP.id`.
5. After approval, execute the plan. Its creation commands use `lamb test add ASSISTANT_ID TITLE --message "input" --expected "approved expected behavior" --type single_turn`. The expectation must be stored, not only described in conversation.
6. Read `lamb test cases ASSISTANT_ID` back and verify each title, message, type and expected_behavior against the approved proposal. Missing expectations are incomplete creation, not a successful test set. Report any mismatch before running.

## If test cases exist but have never been run

When running them is already requested, include their verified IDs in the plan and run them after its one approval. Do not offer the already-requested work back as a choice.

For RAG assistants running a full test suite, suggest debug mode first:
1. Run `lamb test run {assistant_id} --debug` to check the pipeline (`--bypass` is the earlier name of the option)
2. Read each saved debug run with `lamb test run-detail RUN_ID --assistant {assistant_id}` and analyze it:
   - With a knowledge base, is `{context}` populated with actual content? If empty, report that observation; investigate retrieval, filtering and prompt assembly before attributing a cause
   - Are the retrieved chunks relevant text or just formatting/metadata?
   - Is the prompt template correctly structured?
3. If pipeline issues found → report them, suggest fixes
4. If pipeline looks good → run `lamb test run {assistant_id}` (real completions)

For non-RAG assistants, just run the tests directly — no debug run needed.

If the user asks to run tests without a debug run, do it. Don't refuse.

## If test cases have runs but no evaluations

Present and evaluate the actual test results:

1. Show each result in a chat-style format (student question → assistant response)
2. For each, give your preliminary assessment
3. In Auto, evaluate each result against its stored expectation and explain your reasoning. Do not require a human verdict to complete the requested workflow. Human review remains optional.
4. Record your LEGATUS evaluation via `lamb test evaluate RUN_ID ASSISTANT_ID good --notes "Evidence and rationale"` (choose good, bad or mixed as appropriate)

## If test cases have evaluations

Analyze the evaluation patterns and suggest improvements:

1. Summarize: how many good/bad/mixed?
2. For bad results, identify the root cause:
   - Needed passage not retrieved? → raise top-k (for example from 3 to 5) or fix the source or its chunking, as improve-assistant describes; context-aware retrieval helps only follow-up questions
   - Weak system prompt? → propose specific rewording
   - Model limitations? → suggest upgrading
   - Check the input and the actual location of retrieved content for this processor.
3. Propose concrete changes. Apply only changes already covered by the user-approved plan; otherwise prepare one extension.
4. Run the affected cases when rerunning is part of the request or approved branch. Compare actual outputs without another menu.

## Edit an existing test case

Read `lamb test cases ASSISTANT_ID` and identify the exact test case ID.
Use `lamb test update ASSISTANT_ID CASE_ID --expected "new expectation"`
after showing the requested change; the tool queues exact-action confirmation.
When the user supplies the test case and new value, call this command in that
same turn to stage it. A prose proposal alone does not create a pending action.
The command does not save before confirmation: wait for the harness approval,
then read back its result. Do not ask for a separate preliminary approval.
Optional inline fields: `--title`, `--description`, `--message` (replaces the
messages with one user turn), `--type`. Omitted fields, test case ID, previous
runs and evaluations remain unchanged. Empty `--expected ""` clears it.
Do not create a replacement or invent a UI editor. Read the test case back, then
run only the affected case with `lamb test run ASSISTANT_ID --case CASE_ID`.
Read the saved result and evaluate that run explicitly.

## Critical rules

**Finish the requested workflow.** Progress updates never require a reply. Optional next-step suggestions belong only after the request is satisfied.


## Evidence-backed reports

Before reporting totals, read `lamb test runs ASSISTANT_ID`, each relevant run-detail, and `lamb test evaluations ASSISTANT_ID`. Report actual stored run IDs, expected behavior, outputs and good/bad/mixed evaluations. An execution success is not an expectation pass; missing evaluations remain unevaluated. Include an intentionally unmet expectation to verify that the test process can report failure. After a user-approved improvement, rerun and compare actual results rather than assuming the change helped.

For saved multi-turn assistant chat, use `lamb assistant chat ID --message TEXT --persist`, retain the returned chat_id and pass it with --chat-id on later turns. Do not claim continuity when no chat_id is returned. Inspect analytics for actually persisted activity; bypass calls are not student conversations.


## Command sequence and result checks

Use a verified ASSISTANT_ID. Derive and disclose reasonable expectations from the purpose and instructions; for a case about the content of a knowledge base or a document, from that material, read first. An expected answer that only repeats its question tests nothing. Ask only if a missing pedagogical decision materially changes what success means. After the user approves the test cases:
```aac-command
lamb assistant get ASSISTANT_ID
lamb test cases ASSISTANT_ID
lamb test add ASSISTANT_ID "Approved test case title" --message "Approved input" --expected "Approved expected behavior" --type single_turn
lamb test cases ASSISTANT_ID
lamb test run ASSISTANT_ID --case CASE_ID
lamb test runs ASSISTANT_ID
lamb test run-detail RUN_ID ASSISTANT_ID
lamb test evaluate RUN_ID ASSISTANT_ID good --notes "LEGATUS verdict and observed evidence"
lamb test evaluations ASSISTANT_ID
```

CASE_ID and RUN_ID must come from actual responses. Check saved expected_behavior, actual output, effective model, run status and evaluation verdict. Use bad or mixed for unmet/partly met expectations; never record good merely because execution succeeded. For a batch, inspect every returned run, including failures; do not substitute bypass after a real run fails. Summaries report stored counts and identify unevaluated runs. For initial quality testing, propose a deliberately unmet expectation and explain its purpose before creating it. After an approved assistant edit, rerun the same test case and compare actual evidence.

## Show the user the workspace

After creating or running tests, use `frontend-manage open assistant ASSISTANT_ID --tab tests` to show the results. This requires a connected frontend. Claim navigation only after an opened result. A blocked/unavailable result means guide the user instead; do not retry automatically.


## Guided workspace handover

For Auto, save the requested report and finish; the application provides Show me and Test results buttons without moving the workspace. For an explicit navigation request use `frontend-manage open assistant ASSISTANT_ID --tab tests` and identify the actual saved test cases/results. The view refreshes on each navigation. Do not claim a failed test or pending evaluation passed. Opening Tests alone never executes or evaluates tests.

At completion, expose the verified destination through lamb plan finish --resource TYPE --id ID --tab TAB, or the saved report. The Show me button navigates only when clicked and respects unsaved edits. Use frontend-manage open only when the user explicitly asks to open a view now; wait for status=opened before claiming it opened. A failed navigation never justifies repeating a successful write.

## Test case detail and multi-turn input

`lamb test case-detail CASE_ID ASSISTANT_ID` reads a saved test case. `lamb test delete-case CASE_ID ASSISTANT_ID` requires explicit deletion approval; never delete to simulate editing. `lamb test add ASSISTANT_ID TITLE --messages '[{"role":"user","content":"first question"},{"role":"user","content":"follow-up"}]' --type multi_turn --expected TEXT` accepts inline JSON without local files. Do not combine --messages and --message. `lamb test run ASSISTANT_ID --timeout 900` bounds waiting; on timeout inspect `lamb test runs ASSISTANT_ID` before retrying because some runs may have completed.


## System prompt filters

For a Notepad page, follow manage-notepads. A preview is an example. Check the actual conversation for its assignment. A new conversation draws again, even for the same student.

Random filters resolve {{RANDOM:minimum-maximum}} in the system prompt once at conversation start. Values remain fixed across turns, reloads and forks. Preview with `lamb assistant preview-filters ASSISTANT_ID`: this is a sample only, with no model call or saved realization. Use `lamb assistant chat ASSISTANT_ID --message "Hello" --persist` for a saved interview; reuse its --chat-id and --persist for follow-ups. Stateless debug and saved tests initialize temporary context and support enabled filters without saved chat IDs. Use create-assistant or improve-assistant to configure filters through normal application approval, or Advanced Mode > Prompt filters in the UI. Configuration edits affect new conversations. Privacy sanitization is not implemented.


## Conversation initialization

Saved evaluations initialize the assistant system prompt, including conversation-start random filters, in temporary context without creating a chat. A fixture containing several turns is one fresh evaluation case. Normal persisted chats retain their initialized prompt across turns; teacher edits apply to new conversations. Do not confuse a prompt preview with a model test.


## Auto plan example

The teacher in this example has asked for a saved test report. Omit
the entire `report` field unless the teacher has requested one. Using
a previous report as the basis for tests does not request another report.

After reading assistant 7 and discovering that a useful new case is needed, prepare all case data and execution at once with the prepare_plan tool. Every value is its own field, written as plain text. Adapt IDs, content and counts to the actual task:

```json
{
 "title": "Test assistant 7 and report",
 "steps": [
  {
   "id": "normal",
   "title": "Create a normal-use case",
   "operation": "test add",
   "arguments": [
    7,
    "Normal"
   ],
   "options": {
    "message": "Explain photosynthesis",
    "expected": "Explain light, water and carbon dioxide in age-appropriate language"
   }
  },
  {
   "id": "run_normal",
   "title": "Run the normal-use case",
   "operation": "test run",
   "arguments": [
    7
   ],
   "options": {
    "case": {
     "ref": "normal.id"
    }
   },
   "after": "normal"
  }
 ],
 "assistant_calls": 10,
 "tool_estimate": 12,
 "evaluate": true,
 "report": {
  "title": "Assistant test report",
  "assistant_id": "7"
 }
}
```

After approval, call `lamb plan execute`. Each test run must use a specific case, given as {"ref": "step.id"} for a case created in the plan. A saved multi-turn fixture is one completion on its supplied history, not a simulation with one model call per supplied message. A retry must be an explicit additional step/branch and count toward the allowance.

If the approved plan includes `"evaluate": true`, it already covers
one evaluation for each answer it produces. After execution read the
runs and issue the evaluation commands directly. Do not prepare or
extend a plan to save these verdicts. If a command fails, check the
actual answered runs and the evaluations already stored.

Read each returned run. Use its verified IDs with `lamb test evaluate RUN_ID ASSISTANT_ID good --notes "Observed evidence and rationale"`, choosing good, bad or mixed honestly. These are LEGATUS evaluations, not human confirmations. If the plan includes a report, distinguish execution errors, unmet expectations, hypotheses and verified causes with `lamb report save --content "Report with actual cases, run IDs, verdicts, evidence and limitations"`. Complete the plan with `lamb plan finish`, including when no report was requested. Do not ask the teacher to grade every answer, choose the next already-approved step, or confirm continuation.
