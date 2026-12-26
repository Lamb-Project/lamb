# Moodle forum news and recovery

Use `moodle runs` to recover the last result after a lost reply or Stop. Use `moodle continue RESULT_ID` on the latest paused run. Retrying an already consumed handle returns the same next result after checking access. `moodle evidence RESULT_ID` reads the original evidence.

## What coverage means

The search reads discussions in order of last activity. It stops at an ordinary discussion older than the requested window. Moodle places a scheduled discussion by its start date, so one with older activity does not end the search. Old pinned and starred discussions can come first. A discussion created before the end of the window can still contain matching posts even when its latest reply is newer. Without reliable dates LAMB reads the thread.

The search checks each nonempty page again, ending with page one. A moving thread can trigger one more scan of that forum. A second movement leaves coverage incomplete. Every forum keeps the cutoff set when the check started. Start a new check to include later posts. A short page may be followed by visible discussions. An empty page with a warning immediately ends that forum with partial coverage. Repeated pages, malformed responses, hidden or deleted material and oversized discussions leave an explicit gap. A transient read error pauses for continuation. An unavailable forum does not prevent checking other forums.

The limits of 160 requests and 90 seconds per step, 12 steps, 1,920 requests, 2,000 posts and 2 MiB of retained source per run are safety ceilings. A step also has a post limit of at most 200. Authorizing courses, listing and checking pages and loading each discussion all cost requests. The time limit is checked before a request. An in-flight Moodle request can take additional time. Check `coverage.complete`, `budget.stopped_reason` and `continue_command` before interpreting results.

## Access, interruption and upgrades

A command verifies current enrolment and instructor roles. Role evidence lasts only within that command. Moodle's [course-profile service](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/user/externallib.php#L944-L988) indexes course IDs by user ID, so a teacher's roles across courses are verified individually. A fresh check excludes courses without an instructor role.

If checking the courses leaves no time or requests to advance the search, LAMB keeps the same result ID and explains why in `moodle runs`. You can retry that ID when Moodle is faster. A retry checks the roles again. Requests already spent still count toward the total. For a persistently slow site, run smaller checks such as `moodle news --course 12 --course 34 --month 2026-09` with the original dates and time zone. Each new check covers only the selected courses.

A previously released mixed-course result is immutable. If any retained course loses instructor access, LAMB withholds the whole result, including previews, continuations and evidence. Start a new check for the courses you still teach. An incomplete access check cannot release prior text. After a temporary failure, retry the same handle. A connection change invalidates access to the prior connection's handles.

LAMB persists the previous cursor transition and reserves the next request together, before contacting Moodle. A crash or Stop may charge an unused request. An interrupted read may be repeated after recovery. Retained post IDs are unique. Stop is checked again after a checkpoint and before a remote request. Publication saves the final cursor separately from the immutable result.

Continuation version 3 uses Moodle's last-post order and includes the activity date in its page fingerprint. The request budget still protects courses with many active threads. Paused runs with missing or unfamiliar versions require a new check. Their recovery listing explains this and their saved evidence remains readable with current permissions until expiry.

## Reproducing the checks

From the backend test environment, run `python -m pytest -q tests/test_moodle_forum_progress.py tests/test_moodle_tasks.py tests/test_moodle_resume.py tests/test_moodle_review_regressions.py tests/test_moodle_slow_courses.py`. These tests use independent synthetic course and post inventories, verify exact post IDs and check actual request counts. The fixture thresholds describe those inputs. A Moodle server can respond differently.


## Verifying a reply

First select your instructor course using `moodle course get COURSE_ID`. Read the thread with `moodle forum posts DISCUSSION_ID --forum-id FORUM_ID`. When Moodle news gives a `discussion_page`, you can add `--discussion-page PAGE`. Page numbers start at zero and use creation order, with 50 discussions per page. A changed page calls for a fresh read.

The regular command `moodle forum reply --post-id POST_ID --message "Reply text"` works for a known parent or an opening post located within the bounded list. Use the actual post ID. The discussion ID identifies the thread. After reopening a session you can supply `--forum-id FORUM_ID --discussion-id DISCUSSION_ID` and optionally `--discussion-page PAGE`. An unknown nested post requires a thread read or explicit coordinates.

LAMB retains up to 256 recent post and discussion locations of each kind per session. A location contains only IDs and an optional page. Each attempt checks current permissions and the course inventory, searches at most eight pages of discussion metadata, opens one matching thread and checks the discussion and forum again before the approved write. This allows up to 14 read requests for verification. If verification times out, the discussion has moved, the parent is missing or your role has changed, LAMB stops before sending.

## When Moodle may already have published a message

If Moodle loses the response, LAMB reads the thread or recent discussions. An exact match from the connected author in the right place since the attempt confirms publication. LAMB gives you the link. If the message is absent, LAMB waits three seconds and checks again. Only two conclusive misses allow a single resend of the approved message. LAMB verifies the course and target again before sending. Moodle's clock may run behind LAMB's. If an identical message is dated up to five minutes before the attempt, LAMB sends nothing and asks you to check the forum. A very late first delivery, or a clock further behind, can still cause a duplicate.

If Moodle is unavailable or the evidence is unclear, LAMB stops. Ask LEGATUS to check again using the identical message and destination. A similar post needs your review. Changing the message or switching accounts could cause a duplicate.

Before delivery LAMB records a timestamp and a fingerprint of the account, site, course, target and message. This private record contains no message text. Restarting LAMB or reconnecting preserves the check. Acknowledgement, a verified match or an explicit refusal of the first attempt clears the reservation so you can later send the same text intentionally. If Moodle refuses the resend, the reservation stays, because the first copy is still unconfirmed.

The existing private storage inventory counts pending outcomes under `forum_outcomes`. It returns sizes and counts without exposing the message or its fingerprint. Routine cleanup can reclaim abandoned temporary files after an hour. It preserves pending outcomes. After restoring a backup, check Moodle for any posts that may have been sent after the snapshot. A restored school cannot know about those later submissions.

Run `python -m pytest -q tests/test_moodle_forum_targets.py tests/test_moodle_writes.py tests/test_moodle_forum_delivery.py tests/test_moodle_forum_recovery.py` to check this contract.
