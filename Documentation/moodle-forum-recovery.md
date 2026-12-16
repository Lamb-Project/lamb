# Moodle forum news and recovery

Use `moodle runs` to recover the last result after a lost reply or Stop. Use `moodle continue RESULT_ID` on the latest paused run. Retrying an already consumed handle returns the same next result after checking access. `moodle evidence RESULT_ID` reads the original evidence.

## What coverage means

A check looks for new posts within the requested half-open interval up to the start of the run. A late reply cannot change the traversal order. The check observes Moodle over time. Changes in forum membership, a moved discussion or a change to the root post can make coverage partial.

A short page may be followed by visible discussions. Reading continues to the first empty page. The reader verifies each nonempty page by its ordered discussion IDs, root post IDs and pinning. An empty page with a warning immediately ends that forum with partial coverage. Repeated pages, malformed responses, hidden or deleted material and oversized discussions leave an explicit gap. A transient read error pauses for continuation. An unavailable forum does not prevent checking other forums.

The limits of 160 requests and 90 seconds per step, 12 steps, 1,920 requests, 2,000 posts and 2 MiB of retained source per run are safety ceilings. A step also has a post limit of at most 200. Authorizing courses, listing and checking pages and loading each discussion all cost requests. The time limit is checked before a request. An in-flight Moodle request can take additional time. Check `coverage.complete`, `budget.stopped_reason` and `continue_command` before interpreting results.

## Access, interruption and upgrades

A command verifies current enrolment and instructor roles. Role evidence lasts only within that command. Moodle's [course-profile service](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/user/externallib.php#L944-L988) indexes course IDs by user ID, so a teacher's roles across courses are verified individually. A fresh check excludes courses without an instructor role.

A previously released mixed-course result is immutable. If any retained course loses instructor access, LAMB withholds the whole result, including previews, continuations and evidence. Start a new check for the courses you still teach. An incomplete access check cannot release prior text. After a temporary failure, retry the same handle. A connection change invalidates access to the prior connection's handles.

LAMB persists the previous cursor transition and reserves the next request together, before contacting Moodle. A crash or Stop may charge an unused request. An interrupted read may be repeated after recovery. Retained post IDs are unique. Stop is checked again after a checkpoint and before a remote request. Publication saves the final cursor separately from the immutable result.

Continuation version 2 uses [Moodle creation order](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/mod/forum/classes/local/vaults/discussion_list.php#L58-L66) and includes the root post ID in its page fingerprint. Paused runs with missing or unfamiliar versions require a new check. Their recovery listing explains this and their saved evidence remains readable with current permissions until expiry.

## Reproducing the checks

From the backend test environment, run `python -m pytest -q tests/test_moodle_forum_progress.py tests/test_moodle_tasks.py tests/test_moodle_resume.py tests/test_moodle_review_regressions.py`. These tests use independent synthetic course and post inventories, verify exact post IDs and check actual request counts. The fixture thresholds describe those inputs. A Moodle server can respond differently.


## Verifying a reply

First select your instructor course using `moodle course get COURSE_ID`. Read the thread with `moodle forum posts DISCUSSION_ID --forum-id FORUM_ID`. When Moodle news gives a `discussion_page`, you can add `--discussion-page PAGE`. Page numbers start at zero and use creation order, with 50 discussions per page. A changed page calls for a fresh read.

The regular command `moodle forum reply --post-id POST_ID --message "Reply text"` works for a known parent or an opening post located within the bounded list. Use the actual post ID. The discussion ID identifies the thread. After reopening a session you can supply `--forum-id FORUM_ID --discussion-id DISCUSSION_ID` and optionally `--discussion-page PAGE`. An unknown nested post requires a thread read or explicit coordinates.

LAMB retains up to 256 recent post and discussion locations of each kind per session. A location contains only IDs and an optional page. Each attempt checks current permissions and the course inventory, searches at most eight pages of discussion metadata, opens one matching thread and checks the discussion and forum again before the approved write. This allows up to 14 read requests for verification. A timeout, moved discussion, missing parent or revoked capability prevents posting. Inspect the result of an interrupted write before requesting any retry.

Run `python -m pytest -q tests/test_moodle_forum_targets.py tests/test_moodle_writes.py` to check this contract.
