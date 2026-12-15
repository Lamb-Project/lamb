# Add an LTI activity to LAMB 0.9

A course link identifies one activity. Its stored `activity_type` selects a trusted Python module for setup, teacher and student launches, and any extra endpoints. All installed modules run inside LAMB and share its database. Treat their code as trusted backend code. They are installed with the application and imported at startup.

Start with [the launch map](lti_landscape.md) for the distinction between course activities, Creator sign-in and direct assistant links.

## 1. Try a complete activity in a disposable deployment

Create `backend/lamb/modules/orientation/__init__.py` with the following code. Set `ORIENTATION_DEMO_ORG` to the numeric ID of one test organization in that deployment before starting the backend. The example is hidden from the picker when the variable is absent. It has no student records, model calls, grades or external services. Its public ready page returns a constant string. The other two pages are reached by signed launches.

```python
import os

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from lamb.modules.base import ActivityModule, SetupField

router = APIRouter()


@router.get("/ready")
def ready():
    return PlainTextResponse("Setup complete. Return to your course to open the activity.")


class Orientation(ActivityModule):
    name = "orientation"
    display_name = "Course orientation"
    description = "Read a short introduction to the course"
    requires_assistants = False

    def enabled_for_org(self, organization_id):
        return str(organization_id) == os.environ.get("ORIENTATION_DEMO_ORG")

    def get_setup_fields(self):
        return [SetupField(name="title", label="Activity name", field_type="text", required=True)]

    def get_routers(self):
        return [router]

    def get_migrations(self):
        return []

    def on_activity_configured(self, activity_id, setup_data):
        # The common router already stores the title as the activity name.
        pass

    def on_activity_reconfigured(self, activity, added_ids, removed_ids):
        pass

    def configured_redirect(self, public_base, activity, lms_user_id, lms_email, lms_instance=""):
        return public_base + "/lamb/v1/modules/orientation/ready"

    def on_instructor_launch(self, ctx):
        return PlainTextResponse("The introduction is available in this course.")

    def on_student_launch(self, ctx):
        return PlainTextResponse("Welcome. Start with the course reading list.")

    def launch_user(self, activity, username, display_name, lms_user_id,
                    is_instructor=False, lis_result_sourcedid=None):
        return None

    def get_dashboard_stats(self, activity):
        return {}

    def get_dashboard_chats(self, activity, assistant_id=None, page=1, per_page=20):
        return {"chats": [], "total": 0, "page": page, "per_page": per_page}

    def get_dashboard_chat_detail(self, activity, chat_id):
        return None

    def get_frontend_build_path(self):
        return None


module = Orientation()
```

Start a new course activity as a teacher in that school. Select **Course orientation**, enter a title, then save. The ready page sends the teacher back to the course in words. Open the activity again as a teacher and as a learner and check the two messages. Repeat the picker check with another organization where the module is disabled.

The variable controls whether the module is offered during setup. In a real module, check current access again on every launch and data request. The sample serves fixed text and has no protected resources. Use a throwaway database so no live activity ever depends on this example.

## 2. Choose a durable key and a narrow contract

[ActivityModule and SetupField](../../backend/lamb/modules/base.py) define the hooks. [Discovery](../../backend/lamb/modules/__init__.py) imports child packages in stable order and reads their exported `module` objects. Only one object can own a name. The inner FastAPI app registers the routers and the outer lifespan checks storage. Discovery must be repeatable with the same objects. Keep per-launch state out of the singleton.

* Pick a key matching `[a-z][a-z0-9_-]*`. Existing links keep this key across releases. A display-name change is safe. A key change needs a data migration and a plan for bookmarked links.
* Give the module a display name and description. Set `requires_assistants = False` only for a workflow that can complete setup without them.
* Implement `enabled_for_org` for organization policy. Use `unavailable_reason` for restrictions that also depend on this teacher or the available assistants. Return `None` when the teacher can create it. The picker and the configure endpoint both evaluate eligibility.
* Give each setup field a unique, stable name. Available types are `text`, `textarea`, `number`, `datetime`, `checkbox`, `select` and `radio`. For the last two provide a non-empty list of distinct string values and labels. The first choice is the default in the shared form. Use integers for number fields and booleans for checkboxes.
* The [setup validator](../../backend/lamb/modules/setup.py) projects the payload onto the chosen fields. Launch identity, resource, activity kind, organization selection, assistant selection and fixed chat visibility belong to the common router. An assessment can still carry an earlier evaluator selection. Verify any extra domain constraints before saving or calling an outside service.

## 3. Persist only the state the workflow needs

Migration 28 in [the core schema](../../backend/lamb/migrations.py) added `activity_type` with the default `chat` and the `setup_config` column for older databases. The common router creates the activity first. A new activity whose setup hook fails is removed so the teacher can retry. If your hook also writes elsewhere, arrange its own transaction or compensation. A removed LAMB row cannot undo a remote action.

Use the activity ID to save module settings, and re-read the actual persisted settings on subsequent launches. When editing an existing activity the common router requires its owner, preserves organization, kind and visibility, and sends added and removed assistant IDs to `on_activity_reconfigured`. Non-chat modules then receive the setup hook again. Design updates to be repeatable and to preserve earlier work.

Use `get_migrations()` for idempotent module statements, one SQL statement per list item. Each worker may run them. Create tables and indexes with `IF NOT EXISTS`. Use the deployed database prefix for references to shared tables, as in [Supervised Assessment](../../backend/lamb/modules/file_evaluation/__init__.py). Use a numbered core migration for changes with a required order, data conversion or a one-time backfill. Do not include transaction-control statements in the module list.

Test a new database, two starts of an existing one, parallel worker startup and an injected failure partway through setup. A complete deployment must refuse the failed migration and preserve previous records. Check row content and relationships after restore. A foreign key check alone cannot tell you whether rows vanished.

## 4. Implement the two launches and any module pages

The [LTI router](../../backend/lamb/lti_router.py) creates an `LTIContext` after validating the launch. Implement both role hooks. Read the stored activity by the verified link, check the current grant and issue only credentials for that role and activity. A setup or teacher credential must never be reused for a student. `configured_redirect` controls the destination after the first save. Omitting it leaves the common default, normally the chat dashboard.

Return FastAPI routers from `get_routers()`. For example, `/ready` above becomes `/lamb/v1/modules/orientation/ready`. The mount point alone authenticates nobody. Require the module's own activity-bound authorization for every endpoint with private data. Keep transcripts, grades and provider credentials out of launch URLs and logs.

For an activity with no chat history, return empty dashboard results as in the example. For a conversational activity, preserve the current teacher access checks, disclosure and identity choices. Use [the chat module](../../backend/lamb/modules/chat/__init__.py) and [the notice handler](../../backend/lamb/modules/chat/notice.py) as references. A file submission needs its own visibility and grade publication rules. The two workflows have different requirements.

## 5. Build only the frontend you need

The shared [setup page](../../frontend/module-chat/src/routes/setup/+page.svelte) renders the declared fields. The example above needs no new frontend. For a full application, follow the explicit mounts in [backend/main.py](../../backend/main.py) and build stages in [backend/Dockerfile](../../backend/Dockerfile). The built-in modules return `None` from `get_frontend_build_path()`. A Python return value alone cannot install a browser application.

| Source under `frontend/` | Responsibility | Output under `frontend/build/` |
| --- | --- | --- |
| [svelte-app](../../frontend/svelte-app/package.json) | Creator and administration | Root application |
| [module-chat](../../frontend/module-chat/package.json) | Activity setup, teacher dashboard and native chat | `m/chat/` |
| [module-file-eval](../../frontend/module-file-eval/package.json) | File upload, evaluation progress and grading | `m/file-eval/` |
| [chat-markdown](../../frontend/chat-markdown/package.json) | Local `@lamb/chat-markdown` dependency of Creator and chat | Bundled into its consumers |

Each app uses npm. This tree has no `@lamb/ui` package or pnpm workspace. The Docker build installs Creator and chat with `npm install --install-links` and installs the file app with `npm install`. Follow those steps in a clean checkout. Build Creator first because it prepares the shared build directory. Then build each module into its subdirectory. A production build also needs the asset mount, runtime configuration endpoint and direct-link fallback for each browser app. Check English, Spanish, Catalan and Basque labels.

## 6. Verify before shipping

From `backend/`, in the test environment with an isolated database, run the focused contract and launch checks.

```sh
python -m pytest -q tests/test_lti_module_contract.py tests/test_lti_activity_kinds.py \
    tests/test_lti_modules_without_assistants.py tests/test_activity_access.py \
    tests/test_lti13.py tests/test_lti13_entries.py
```

[The contract suite](../../backend/tests/test_lti_module_contract.py) checks repeat discovery, one mount per route, repeated SQL, malformed declarations and a synthetic module through the real setup endpoints. Run the module's own role and persistence tests too. In `frontend/module-chat/` run `npm run check` and `npx vitest run`. Exercise a brand new link, a returning teacher, an additional teacher, a learner and an unconfigured learner on both supported LTI versions. Test setup refusal followed by correction, switching organizations and returning to an old link.

For an assessment, submit a synthetic document, observe the proposed score, review it and verify that the learner sees only the published grade. Read the result independently from the LMS. Avoid live classes, real submissions and production keys during development.
