# Finding service failures

Open **Organization Admin** and expand **Service log** on the dashboard.
The site administrator can open **Admin** for the installation totals and
the names of affected organizations. Open an individual organization's
dashboard to narrow the results. **Refresh** starts again with the newest
entries.

Failures of the same kind within an hour share one entry. The count at the
top includes all occurrences in the last 30 days, including the current
hour. Times use the browser's local time zone. This is a history of failed
operations. Refreshing the list does not probe the services.

| Entry | What to check |
|---|---|
| Knowledge base | The organization’s KB server URL, availability and API credentials. A successful health check can still be followed by a failed request. |
| Assistant retrieval | The link from the simple retrieval plugin to its configured KB service. A single question can query multiple collections. |
| Model | The organization's enabled models, credentials, rate limits and connection to its provider. Errors while streaming also count. |
| Connector or plugin | The selected connector, prompt processor and retrieval plugin must be installed and enabled on the server. |

A timeout may be temporary. If it repeats, compare the affected hours and
organizations with the provider's availability. A rate limit may require
waiting for capacity. An access refusal warrants checking credentials before
sending more requests.

## Scope and storage

Schema 54 stores an organization ID, hour, service and reason codes, first
and last occurrence times and a count. The table contains no user identifier,
request text, URL, credentials or provider message. Organization names on
the site view come from the organization directory. The server removes
expired groups when writing new occurrences and excludes them on every read.

The log covers calls through Creator’s knowledge base manager and paged
directory, simple assistant retrieval and the assistant completion runner.
Cancellation, local quota refusals, validation failures and a missing
individual KB file are outside this log. Recording is best effort. If the
database is busy or unavailable the counter can miss a failure. The original
request still follows its normal error handling. Counts need no email,
telemetry service or periodic background task.

The authenticated endpoints are `GET /creator/admin/org-admin/service-log`
and `GET /creator/admin/service-log`. Both accept `limit` (1 to 100) and
`offset` (starting at 0). The organization endpoint accepts an optional
`org` slug and checks the caller's authority over that organization.
