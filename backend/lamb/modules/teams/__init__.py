"""An LTI entry point to the existing Team workspace. No grade or submission service."""
from lamb.modules.base import ActivityModule
from . import pages


class TeamsModule(ActivityModule):
    name = "teams"
    display_name = "Team RAG workshop"
    description = "Students join one shared Team to build and test assistants together. No grades or deadlines."
    requires_assistants = False

    def get_migrations(self):
        return []

    def get_routers(self):
        return [pages.router]

    def get_setup_fields(self):
        return []

    def on_activity_configured(self, activity_id, setup_data):
        pages.workshop.bind(pages.database(), activity_id, setup_data)

    def on_activity_reconfigured(self, activity, added_ids, removed_ids):
        raise pages.workshop.unavailable()

    def on_student_launch(self, ctx):
        return pages.launch(ctx, instructor=False)

    def on_instructor_launch(self, ctx):
        return pages.launch(ctx, instructor=True)

    def launch_user(self, activity, username, display_name, lms_user_id, is_instructor=False,
                    lis_result_sourcedid=None):
        # Only a verified course launch can join the workshop.
        return None

    def get_dashboard_stats(self, activity):
        return {}

    def get_dashboard_chats(self, activity, assistant_id=None, page=1, per_page=20):
        return {"chats": [], "total": 0, "page": page, "per_page": per_page}

    def get_dashboard_chat_detail(self, activity, chat_id):
        return None

    def get_frontend_build_path(self):
        return None


module = TeamsModule()
