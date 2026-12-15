# Which LTI entry opens which page in LAMB 0.9?

Choose the integration by the task. A single course activity has a persistent setup, a teacher and a roster. A direct publication opens one assistant. A Creator launch takes an instructor to their workspace.

| Task | LTI 1.1 endpoint | LTI 1.3 entry |
| --- | --- | --- |
| Configure or open a course activity | `POST /lamb/v1/lti/launch` | Unified launch with no `lamb_tool` |
| Open an organization's Creator workspace | `POST /lamb/v1/lti_creator/launch` | Unified launch with `lamb_tool=creator` and `organization` set to the organization slug |
| Open one published assistant | `POST /lamb/v1/lti_users/lti` | Unified launch with `lamb_tool=assistant` and `assistant` set to the publication key |

The two specialized endpoints in the middle column accept signed LTI 1.1 launches. LTI 1.3 instead uses `/lamb/v1/lti/login` and `/lamb/v1/lti/launch`. The last column names custom parameters in the signed LTI message. Use the registration information for the deployment. No course secret or teacher session belongs in a custom parameter.

## How a course link opens

1. The [unified router](../../backend/lamb/lti_router.py) accepts a signed LTI 1.1 launch or a bound LTI 1.3 login transaction. The 1.3 [login and registration routes](../../backend/lamb/lti13/router.py) include the tool's public keys at `/lamb/v1/lti/jwks`. After [protocol verification](../../backend/lamb/lti13/protocol.py), a custom Creator or assistant entry is dispatched by [the entry handler](../../backend/lamb/lti13_entries.py). An unknown nonempty entry is refused.
2. An ordinary launch resolves the resource link to an activity. For 1.3 the internal key includes the platform registration and deployment context. The external course link alone cannot identify the activity across installations. Keep the installation and subject association when migrating.
3. For an active activity, LAMB applies the organization access rules and resolves the saved `activity_type`. The module receives an `LTIContext` through `on_instructor_launch` or `on_student_launch`. An older chat retains the default type `chat`. An unknown installed key must be restored or migrated. The code refuses to guess a replacement.
4. For a new activity, a learner sees the waiting page. An instructor uses the Creator accounts associated with this LMS identity. A Creator code can add access to another organization. Choosing an organization determines the kinds of activity and published assistants available there.
5. The shared picker at `/m/chat/setup` requests `GET /lamb/v1/lti/setup/info`. Its `org_modules` map gives each organization's eligible kinds. `modules_fields` supplies the form for each kind. An activity may require no assistants. When an organization has no available kind the instructor can go to Creator.
6. `POST /lamb/v1/lti/configure` verifies the launch, teacher, chosen organization, activity type, fields and allowed assistants before creation. On success the client follows the response's `redirect_url`. A later course launch uses the saved type. The owner can change permitted settings and assistant selections. Organization and type are fixed for the life of this link.

## Where the course activity takes each role

| Stored kind | Instructor | Learner |
| --- | --- | --- |
| [`chat`](../../backend/lamb/modules/chat/__init__.py) | Native dashboard, permitted transcript review and entry to chat | Disclosure when required, then the native activity chat |
| [`file_evaluation`](../../backend/lamb/modules/file_evaluation/__init__.py) | Supervised Assessment setup and grading | Submission, progress and published feedback |
| [`llm_access`](../../backend/lamb/modules/llm_access/__init__.py) | Activity allowance, keys and usage | Notice and access to an individual key when eligible |

Additional installed modules may appear according to the organization's settings and the instructor's rights. The pages for a direct assistant publication, Creator sign-in and a course activity are different paths. Test disclosure and identity handling on the exact link the institution will use.

## Permissions and grades

* Teaching access to the course activity does not transfer ownership of the Creator assistant. Test a second instructor from the LMS as well as the original author.
* In a chat, a teacher can review the activity's conversations. Identifying the writer is a separate choice. Text and uploaded documents may still identify a learner. Test with synthetic material.
* For supervised assessment use a published assistant prepared for rubric evaluation. The evaluator's proposed score and the teacher's unpublished correction stay off the learner view. Check the publication operation and then verify the LMS gradebook independently. The 1.1 Basic Outcomes service and 1.3 Assignment and Grade Services require different launch information.
* After upgrading an existing deployment, try a returning instructor and learner on the same link. A newly created link alone cannot confirm that earlier identities, conversations and grades survived.

## Where to look next

[Add an activity](activity_modules.md) for a runnable example, the shared form and database hooks. [Upgrade to native chat](../native-student-chat-upgrade.md) for the rehearsal and recovery steps. The [legacy publication](../../backend/lamb/lti_users_router.py) and [Creator](../../backend/lamb/lti_creator_router.py) adapters document the separate 1.1 integrations in code.
