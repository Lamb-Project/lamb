---
summary: The next knowledge pack, being written. Activity analysis asks which learning scenario to use instead of picking one from the list by itself.
---

## What this version is for

This is the pack being prepared to follow 2.0, the pack that ships with LAMB 0.9. It keeps everything 2.0 does and corrects guidance that JAP acceptance tests showed LEGATUS following wrongly.

It changes without notice while it is a beta. Use it in an organization where you try things out.

## What changed

Compared with pack 2.0:

- **The scenario is the teacher's choice.** Before analysing an assistant's activity, LEGATUS asks once whether to use one of your learning scenarios, define one or proceed with a general analysis, also when you clicked Full audit. It uses a scenario without asking only when you selected it for the session. Pack 2.0 told it both to ask and to use any scenario that looked relevant, and in English it chose one from the list without asking.

## Guides in this version

| Guide | What it helps with | For | Needs |
|---|---|---|---|
| `about-lamb` | Help educators choose a grounded learning design using documented methodology and installed capabilities | Every creator |  |
| `chat-with-assistant` | Run real assistant conversations, preserve chat history and verify behavior | Every creator |  |
| `configure-agent` | Explain current model availability and who can change the agent configuration | Every creator |  |
| `create-assistant` | Guide through creating a new assistant | Every creator |  |
| `explain-assistant` | Show how the assistant works internally | Every creator |  |
| `improve-assistant` | Review and suggest improvements | Every creator |  |
| `inspect-activity` | Investigate teaching activity, learning difficulties and assistant performance; propose dimensions or a full audit and save dated evidence-based reports | Every creator |  |
| `manage-knowledge-base` | Create and inspect knowledge bases, check files and ingestion status, and verify retrieval | Every creator |  |
| `manage-learning-scenarios` | Create, edit, duplicate and remove personal learning scenarios; choose a default or inspect conversation context | Every creator |  |
| `manage-rubric` | Create, explain and edit rubrics and bind them to assistants | Every creator |  |
| `manage-templates` | Create, inspect, edit, duplicate, share and export prompt templates | Every creator |  |
| `moodle-assessment-draft` | Review a submission and draft feedback, a proposed grade and an evidence-based rationale | Every creator | Moodle connected |
| `moodle-course-documents` | Read course files, Pages and Books without importing them, or import them into owned grounding; review size, provenance and replacements | Every creator | Moodle connected |
| `moodle-forums` | Check forum news across courses, inspect evidence, read a thread and draft or post a reply | Every creator | Moodle connected |
| `moodle-triage` | Identify unresolved forum questions, submitted work, deadlines and access signals | Every creator | Moodle connected |
| `publish-assistant` | Publish or unpublish an owned assistant in LAMB, verify status, then guide external LMS setup | Every creator |  |
| `test-and-evaluate` | Generate test cases, run them, evaluate results, and suggest improvements | Every creator |  |
| `test-lti-tools` | Help an admin configure and test LAMB as an LTI tool via the LTI 1.1 Test Platform simulator | System administrators |  |

## Languages

LEGATUS answers in English, Spanish, Catalan or Basque, with a vocabulary checked against the words of the LAMB interface in each language.

## Needs

LAMB 0.9.0 or later, the first version in which a guide is advice. The Moodle guides appear only to a creator who has connected Moodle.
