# Give a class access to a model

[Student setup](student.md) · [Deployment and organization settings](../installation/token-dealer.md)

An **LLM access** activity gives each learner a personal key to use a model in an approved tool. Choose this activity for a coding lab where students work in their own editor. You do not need to publish an assistant.

## Before opening the activity

1. Ask the organization administrator which models and tools are approved, what client features they support, how long usage records are retained and which limits you may allocate. Confirm whether students need the campus network or VPN.
2. Add the institution's LAMB activity tool in the LMS. Keep the link hidden from students while you set it up. A new activity initially offers all models allowed by the organization and opens all day.
3. Launch the link as the instructor. Select the organization where you teach and choose **LLM access**. If it is unavailable, check the selected organization, the gateway setup and the teacher allowance. If the LMS omits your email, ask the administrator which teacher entry holds your allocation.
4. Name the activity. Enter the limits your organization requires and complete setup. On the management page choose **Change limits and timetable**. Select the models students will use. Check the time zone, save and wait for any pending gateway updates to clear.
5. Test using a separate learner account, then make the activity visible. Give the class the [student guide](student.md) and model details. Never hand a shared key to the class.

## Choose a budget

| Control | Effect |
|---|---|
| Activity pool | Everyone draws from the same amount. An early user can consume a large share. |
| Per-student slot | Limits one learner over each fixed interval. It refills at a clock boundary. |
| Per-student total | Follows the learner across replacements in this activity. |

Suppose 25 learners each need up to 8,000 tokens. A pool of 200,000 can cover all 25 totals. A 2,000-token slot can also limit short bursts. With a 120,000-token pool, students may reach the class limit while some still have personal tokens left. A slot refill cannot restore a spent pool or lifetime total.

Use the limits permitted by the school. A pool commits its size against your allowance. Without a pool, each current key commits the per-student total. A slot alone commits no total in advance. Prompts, attached context and replies all use tokens. A local model also consumes capacity.

## Set the opening times

- Choose weekly access, select the weekdays and enter start and end times in the increments shown. Put each window within one local day. Use **Add another weekly window** for a second session.
- Use the course time zone, for example `Europe/Madrid`. **From** and **Until** include those local dates. Read the next change displayed after saving.
- **Open now** overrides the timetable and even the end date. **Close now** keeps access closed. Select **Follow timetable** when the exception ends. Check the status again after a gateway interruption.
- Existing activities retain their own models, interval and time zone when an organization changes its defaults. On the next save review the slot length and windows. That save checks the new policy and can change the interval.

The activity owner changes these settings. Another instructor who launches the activity can help learners and manage their keys from the activity.

## Support learners

The first page shows the whole activity and the latest 14 UTC days with logged requests. **Download all daily totals** includes earlier days too. The gateway may report requests late. Pending tokens from a retired key count toward totals while their dated records are still in transit. A failed request can reflect a provider outage.

Choose **Show individual usage** only for support and access management. Learners at or above 90% of a personal limit appear first. Totals include earlier keys, while the last-use time refers to the current key. An older record may give only the start of the recorded window. Never ask a student for their secret.

- **Block** suspends use and prevents replacement until you unblock the key. Use this for a continuing restriction.
- **Unblock** restores eligibility under the timetable and remaining limits.
- **Revoke** retires that key. In this build, a student with a valid course launch may obtain another key with prior usage carried forward. Use **Block** if the restriction must persist.
- **Revocation pending** means the gateway has yet to confirm removal. Access may still work. Check again and contact the operator if the warning persists.

A standard launch alone cannot tell LAMB that a learner has left the course. Follow the school's roster procedure and explicitly block departed learners where no trusted enrolment feed is connected.
