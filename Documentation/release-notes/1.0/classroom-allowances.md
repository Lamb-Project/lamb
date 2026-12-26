### LLM Access classroom limits (#765)

The activity’s instructors can cover a class through the LMS. The configuring instructor’s LMS identity carries the balance across activities in the organization, including after an email change. Older personal activities use the linked owner. Unlinked legacy records still use their stored billing address. An individual limit is configured by address, and counts in every activity of the instructor who has it.

The choice of pool, individual or combined policy is retired. Students have an interval limit and a total limit. Migration 62 supplies missing limits of 100,000 tokens per interval and 5,000,000 per activity. A class ceiling of zero means unlimited. Student keys keep their usage when replaced. Students see their remaining interval allowance, capped by any lower student or class balance.

Teacher limits default to 10,000,000 per organization interval and 500,000,000 in total. Individual total overrides remain. A zero teacher limit stops use. The worker applies shared limits after processing gateway usage. Calls may finish before the gateway reports them.

The system administrator sets the time zone in the system organization. It defaults to Europe/Madrid. The organization administrator controls the class margin, initially 15 minutes on either side. An explicit zero gives the scheduled times. Existing class intervals stay in force unless changed explicitly. Saving a weekly schedule applies the current margin.

If a selected gateway model disappears, LAMB switches it to the organization default for LLM Access when available. Budget, hours and manual closures stay in force.

The LMS may send an instructor's address in one activity and leave it out in another. Both activities follow the same allowance.
