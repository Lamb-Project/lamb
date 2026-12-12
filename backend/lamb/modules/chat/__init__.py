from lamb.modules.base import ActivityModule, SetupField, LTIContext, module_public_base
from lamb.modules.chat.service import ChatModuleService
from lamb.modules.chat import notice, student
from fastapi.responses import RedirectResponse
from fastapi import HTTPException
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from typing import Dict, Any, List, Optional
import os

logger = get_logger(__name__, component="CHAT_MODULE")


class ChatModule(ActivityModule):
    name = "chat"
    display_name = "AI Chat Activity"
    description = "Students interact with AI assistants in a chat interface."

    def __init__(self):
        self.service = ChatModuleService()
        self.db_manager = LambDatabaseManager()

    def get_migrations(self):
        return []

    def get_routers(self):
        return [notice.router, student.router]

    def get_setup_fields(self):
        return [
            SetupField(
                name="chat_visibility_enabled",
                label="Allow instructors to review chat transcripts",
                field_type="checkbox",
                required=False
            ),
            SetupField(name="identify_chat_originator", label="Identify students in teacher and LEGATUS chat analysis",
                       field_type="checkbox", required=False)
        ]

    def on_activity_configured(self, activity_id, setup_data):
        with student.database() as (db, p):
            db.execute(f"UPDATE {p}lti_activities SET identify_chat_originator=? WHERE id=?",
                       (int(setup_data.get("identify_chat_originator") is True), activity_id))

    def on_activity_reconfigured(self, activity, added_ids, removed_ids):
        # The activity router has already updated the native bindings.
        pass

    def on_student_launch(self, ctx: LTIContext):
        activity = self.db_manager.get_lti_activity_by_resource_link(ctx.resource_link_id)
        if not activity:
            raise HTTPException(404, "Activity not found")
        if notice.needs_notice(self.db_manager, activity, ctx.lms_user_id):
            return notice.notice_page(activity, ctx)
        return student.launch(activity, ctx.username, ctx.display_name, ctx.lms_user_id, lms_instance=ctx.lms_instance)

    def on_instructor_launch(self, ctx: LTIContext):
        """Called when an instructor launches an activity of this type."""
        from lamb.lti_router import _create_dashboard_jwt
        from lamb.lti_activity_manager import LtiActivityManager

        activity = self.db_manager.get_lti_activity_by_resource_link(ctx.resource_link_id)
        if not activity:
             raise HTTPException(status_code=404, detail="Activity not found")

        logger.info(f"ChatModule.on_instructor_launch called for activity {ctx.resource_link_id}")
        logger.info(f"  Instructor: {ctx.display_name} ({ctx.lms_email})")

        lti_manager = LtiActivityManager()
        instructor_email = lti_manager.generate_student_email(ctx.username, ctx.resource_link_id)
        instructor_user = {"email": instructor_email, "display_name": ctx.display_name}

        public_base = module_public_base() 

        dashboard_token = _create_dashboard_jwt(
            activity, instructor_user,
            lms_user_id=ctx.lms_user_id,
            lms_email=ctx.lms_email,
            username=ctx.username,
            lms_instance=getattr(ctx, 'lms_instance', ''),
            launched_at=getattr(ctx, 'launched_at', 0)
        )
        
        redirect_url = f"{public_base}/m/chat/dashboard?resource_link_id={ctx.resource_link_id}&token={dashboard_token}"
        
        return RedirectResponse(
            url=redirect_url,
            status_code=303
        )

    def launch_user(
        self,
        activity,
        username,
        display_name,
        lms_user_id,
        is_instructor=False,
        lis_result_sourcedid=None,
    ):
        return student.launch(activity, username, display_name, lms_user_id, is_instructor)

    def get_dashboard_stats(self, activity):
        return self.service.get_dashboard_stats(activity)

    def get_dashboard_chats(self, activity, assistant_id=None, page=1, per_page=20):
        return self.service.get_dashboard_chats(activity, assistant_id, page, per_page)

    def get_dashboard_chat_detail(self, activity, chat_id):
        return self.service.get_dashboard_chat_detail(activity, chat_id)

    def get_frontend_build_path(self):
        return None

module = ChatModule()
