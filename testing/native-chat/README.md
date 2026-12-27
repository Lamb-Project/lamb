# Native student chat acceptance

## Embedded launches

Use HTTPS for the LMS and the tool, with the public URL pointing to the browser-facing LAMB origin. In a cross-site frame, LAMB tests whether the browser can retain an HttpOnly cookie. HTTPS adds the [Partitioned attribute](https://developer.mozilla.org/en-US/docs/Web/Privacy/Guides/Third-party_cookies/Partitioned_cookies) to keep the session under that site. If the frame cannot retain a cookie, the student can click **Open chat in a new tab**. Allow the LMS frame to open a tab or configure a new-window launch in the LMS. The student can reopen the activity from the course if the button has timed out. Use HTTP only in a local test environment.

A verified embedded launch creates a short-lived form code in schema 48. A single POST can use it within two minutes. The browser receives the chat pass as an HttpOnly session cookie restricted to the activity path. Exit clears it. No change to platform registration is needed. The test visits a cross-site frame twice, exercises the first-entry notice, checks the transcript and exits on each visit. It also opens a publication through the signed OIDC fixture.

## Running the tests

The fixture creates a temporary LAMB container with an empty SQLite database, two synthetic instructors, two seminars and a local echo assistant. It imports archived learning data from a stopped SQLite fixture, including an alternate reply, retained prompt and attachment. Docker publishes three loopback ports for the app, its HTTPS LTI endpoint and a synthetic LMS. The scripts stop their temporary container and remove its network on exit.

Build the Creator frontend first and the module-chat frontend second. The static adapters write to the same build tree. Install the existing Playwright dependency in `testing/playwright`. Run with a local LAMB image built from the candidate or a matching backend dependency image. Set `CHROME_CHANNEL=chromium` for Playwright’s installed Chromium on Linux. The default uses system Chrome.

```sh
(cd frontend/svelte-app && npm install && npm run build)
(cd frontend/module-chat && npm install && npm run build)
(cd testing/playwright && npm install && npx playwright install chromium)
CHROME_CHANNEL=chromium python3 testing/native-chat/run.py --image lamb:local
PYTHONPATH=backend python3 -m unittest discover -s backend/tests -p test_student_chat_import.py
```

The browser exercises signed student and teacher launches, selecting an assigned assistant, keyboard submission, streaming, renaming, archiving, opening history on a phone, participant isolation, the instructor dashboard, a migrated publication link and direct account access. A signed LTI 1.3 browser round trip retrieves the same migrated conversation as LTI 1.1. The four locale cases exercise translated accessible names, keyboard focus and multiline entry. The classroom case starts 24 concurrent learner sessions and submits a duplicate turn in one session. Assertions read the persisted transcript after each turn.

## Markdown browser coverage

The suite sends the parabola lesson in [markdown-sample.md](markdown-sample.md) through the streaming connector. On desktop and phone it reopens the saved answer, checks the table and code structure, decodes the graph image, plays the WebM and the HTML video (MP4 with a WebM fallback) until the playback clock advances, opens Mermaid’s diagram source and verifies the KaTeX radical. The additional cases cover a horizontally scrollable table, an HTML video with a source element and malformed Mermaid with readable source. The image and video assets are local test fixtures.

In student chat, a standalone Markdown link or image pointing to a direct MP4, WebM or Ogg video becomes a player. A standalone HTML video element can also supply a source. Ordinary web pages remain links. Fenced Mermaid diagrams render on completion, with an expandable source view.

## Two teachers and one grade

In Supervised Assessment, two teachers with different LMS accounts open the same submission in their own browsers. The second save is refused, with the saved grade next to the unsaved one. The suite cancels it, saves it after the review, and repeats it with only the feedback changed. It uses LTI 1.1, one invented PDF and no model.

## JAP teacher cases

The teacher must open every transcript listed in the small test class. A read counts when the requested conversation ID, returned ID and number of messages agree. A premature report in JSON mode returns the remaining tasks to the teacher. Both runner modes check all reads again when the exercise ends. The evidence checks run offline with `python -m unittest discover -s testing/native-chat -p test_jap_evidence.py`.

Set `NATIVE_JAP_MODEL` to the name of a model you have configured for the `llm` command. Add `--jap --jap-output NEW_DIRECTORY` to the browser command. The model receives synthetic fixture text. The runner stops before starting the school if no model is selected. The independent model calls the same read-only analytics commands available to LEGATUS through LiteShell. Each command runs with the selected synthetic teacher’s own authenticated account. The model reviews the results and reports discrepancies. The harness compares its tool receipts with known fixture data. The optional JSON action loop lets a configured `llm` model select the same tools when its CLI adapter lacks function calling.

```sh
NATIVE_JAP_MODEL=your-configured-model NATIVE_JAP_JSON_ACTIONS=1 python3 testing/native-chat/run.py \
  --image lamb:local --jap --jap-output /tmp/new-native-chat-jap
```

The model must retrieve the archived transcripts of both seminars through Creator, match each question to its anonymous analysis evidence, and check inventory and analysis as an instructor outside the activity. Creator withholds both identities under either organization setting. The separate LTI dashboard test checks that only the named seminar shows a learner name. The output directory holds synthetic results and the actor’s report. Record the model and inspect its report alongside the assertions.
