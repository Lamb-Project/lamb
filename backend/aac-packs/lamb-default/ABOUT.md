---
summary: Libraries and the new Knowledge Bases. LEGATUS imports documents, builds knowledge bases from them, and moves the assistants of an earlier LAMB one at a time, with your approval and a way back.
---

## What this version is for

These are the LEGATUS guides of LAMB 1.0. Every organization uses them. They keep what the guides of LAMB 0.9 (pack 2.0) did and correct guidance that JAP acceptance tests showed LEGATUS following wrongly.

While the version says beta, they can change with each update of LAMB.

## What changed

Compared with pack 2.0:

- **Libraries and the new Knowledge Bases.** Documents go to a Library once, and from there to every Knowledge Base that needs them. LEGATUS opens the Library where you upload your files, imports web pages, videos and Moodle documents, builds the Knowledge Base, says when each document is ready and tries a question. Pack 2.0 still describes uploading files into a Knowledge Base, which this LAMB no longer does.
- **Move the assistants of an earlier LAMB.** An assistant that uses the old KB Server or a single file keeps answering, but cannot be edited. LEGATUS shows what it uses, copies it to a new Knowledge Base, helps you compare both, and changes the same assistant when you agree. Its links and chats stay, and it can go back.
- **Use a page of exercises.** When the installation supports Notepads, LEGATUS helps you write pages and choose one for each conversation by number, title or a random draw.
- **Check feedback and grades separately.** LEGATUS checks when to use the teacher's wording separately from how much credit to award. During tests it checks the saved evaluator and its rubric before proposing any correction.
- **Design a Supervised Assessment evaluator.** LEGATUS checks the exact assignment with the teacher, helps draft a rubric and feedback examples, and proposes tests with invented submissions. When Moodle is connected it can read the available assignment text and flag omissions. The teacher decides the grading policy and reviews each proposal.
- **Review a shared assistant.** Teachers with an explicit share can read the assistant’s past and future conversations. Creator and LEGATUS hide account identities. An instructor can see student names on the LTI dashboard when the activity allows it.
- **Follow up on a saved activity report.** When a teacher asks for changes and tests based on the last report, LEGATUS looks up the report for that assistant first. The teacher reviews the proposed work and its call allowance before it runs.
- **Choose what to examine.** A teacher asking for advice can choose an aspect of the activity, such as learner reasoning, or request a Full audit. Selecting a scenario only sets the teaching context. When both choices are clear, LEGATUS proceeds directly.
- **The scenario is the teacher's choice.** LEGATUS checks whether the selected scenario fits the assistant before reading conversations. If the scenario is missing or belongs to another course, choose a scenario, define one or ask for general analysis. You keep the focus and dates you already gave, including Full audit.
- **Citing the sources is the teacher's choice.** LEGATUS asks whether students should see the document and page of an answer, and writes it in the instructions of the assistant.
- **Missed retrieval is fixed by reach, not by another processor.** When a test fails because the passage it needs was not retrieved, LEGATUS proposes raising top-k (for example from 3 to 5) or fixing the source and how it was split, then reruns the same test. It no longer proposes context-aware retrieval for this: that processor changes only follow-up questions. New knowledge-base assistants are proposed with top-k 5 instead of 3. Pack 2.0 called more top-k only an experiment, and LEGATUS switched processor on a single question that the switch could not change.
- **LEGATUS says when no guide covers the task.** Pack 2.0 promised this and did not keep it: any mention of knowledge bases loaded the knowledge-base guide, so a comparison of your assistants and their knowledge bases looked covered. That guide now loads by itself only when you ask to create, fill, list, query, check, share or delete a library or a knowledge base, or whether one is ready, and LEGATUS says in one sentence, before the answer, when no guide it has loaded describes the task. Because the instruction alone was not followed, LAMB now reminds LEGATUS of it during the turn, once it has read from two parts of LAMB with no guide loaded. The same reminder asks it to end with what those reads could not establish, which pack 2.0 also promised and LEGATUS did not say without being asked.
- **Saving an activity report.** The activity guide shows one correct save command, on one line, with ’ in place of the straight apostrophe that broke it, and tells LEGATUS to correct a failed save in the same turn instead of repeating it or promising it. It also says that saving the report is never a step of the plan: with pack 2.0 LEGATUS sometimes put it there, the plan was refused and the report was not saved.

## Guides in this version

| Guide | What it helps with | For | Needs |
|---|---|---|---|
| `about-lamb` | Help educators choose a grounded learning design using documented methodology and installed capabilities | Every creator |  |
| `chat-with-assistant` | Run real assistant conversations, preserve chat history and verify behavior | Every creator |  |
| `configure-agent` | Explain current model availability and who can change the agent configuration | Every creator |  |
| `create-assistant` | Guide through creating a new assistant | Every creator |  |
| `design-evaluator` | Help the teacher build, check or revise a rubric assistant for one assignment and draft feedback | Every creator |  |
| `explain-assistant` | Show how the assistant works internally | Every creator |  |
| `improve-assistant` | Review and suggest improvements | Every creator |  |
| `inspect-activity` | Investigate teaching activity, learning difficulties and assistant performance; propose dimensions or a full audit and save dated evidence-based reports | Every creator |  |
| `manage-knowledge-base` | Import documents into libraries, build knowledge bases from them, check that they are ready and verify retrieval | Every creator |  |
| `manage-learning-scenarios` | Create, edit, duplicate and remove personal learning scenarios; choose a default or inspect conversation context | Every creator |  |
| `manage-notepads` | Help a teacher prepare numbered exercises and choose one at the start of each conversation | Every creator |  |
| `manage-rubric` | Create, explain and edit rubrics and bind them to assistants | Every creator |  |
| `manage-templates` | Create, inspect, edit, duplicate, share and export prompt templates | Every creator |  |
| `moodle-assessment-draft` | Review a submission and draft feedback, a proposed grade and an evidence-based rationale | Every creator | Moodle connected |
| `moodle-course-documents` | Read course files, Pages and Books without importing them, or import them into owned grounding; review size, provenance and replacements | Every creator | Moodle connected |
| `moodle-forums` | Check forum news across courses, inspect evidence, read a thread and draft or post a reply | Every creator | Moodle connected |
| `moodle-triage` | Identify unresolved forum questions, submitted work, deadlines and access signals | Every creator | Moodle connected |
| `move-assistant` | Move an assistant of an earlier LAMB (old KB Server or single file) to the new knowledge bases, compare both, change it and go back | Every creator |  |
| `publish-assistant` | Publish or unpublish an owned assistant in LAMB, verify status, then guide external LMS setup | Every creator |  |
| `test-and-evaluate` | Generate test cases, run them, evaluate results, and suggest improvements | Every creator |  |
| `test-lti-tools` | Help an admin configure and test LAMB as an LTI tool via the LTI 1.1 Test Platform simulator | System administrators |  |

## Languages

LEGATUS answers in English, Spanish, Catalan or Basque, with a vocabulary checked against the words of the LAMB interface in each language.

## Needs

LAMB 0.9.0 or later, the first version in which a guide is advice. The Moodle guides appear only to a creator who has connected Moodle.
