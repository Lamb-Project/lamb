"""
Assistant Sharing Service

Encapsulates all business logic for assistant sharing functionality.
The Creator editor replaces a complete recipient list in a single transaction.
"""

from typing import List, Dict, Any
from lamb.database_manager import LambDatabaseManager
from lamb.services import assistant_share_store
from lamb.teams import team_owner
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="SERVICE")


class AssistantSharingService:
    """Service layer for assistant sharing operations"""

    def __init__(self):
        self.db_manager = LambDatabaseManager()

    def check_sharing_permission(self, user_id: int) -> bool:
        """
        Check if user can share assistants.
        Requires BOTH:
        1. Organization has sharing_enabled = true (org-level)
        2. User has can_share = true in their config (user-level)

        Defaults to True if not explicitly set.
        """
        import json as json_lib

        user = self.db_manager.get_creator_user_by_id(user_id)

        if not user:
            return False

        # Check user-level permission (stored in user_config JSON)
        user_config = user.get('user_config', {})
        if isinstance(user_config, str):
            try:
                user_config = json_lib.loads(user_config) if user_config else {}
            except:
                user_config = {}

        user_can_share = user_config.get('can_share', True)  # Default to True

        if not user_can_share:
            return False  # User explicitly blocked from sharing

        # Check organization-level permission
        orgs = self.db_manager.get_user_organizations(user_id)
        if not orgs or len(orgs) == 0:
            return True  # Default to enabled if no org

        # Use the first organization (users typically belong to one org)
        org = orgs[0]

        # Get organization config
        org_data = self.db_manager.get_organization_by_id(org['id'])
        if not org_data:
            return True  # Default to enabled

        config = org_data.get('config', {})
        features = config.get('features', {})
        org_sharing_enabled = features.get('sharing_enabled', True)

        # Both must be true
        return org_sharing_enabled

    def get_organization_users(self, user_id: int) -> List[Dict[str, Any]]:
        """
        Get list of users in current user's organization for sharing UI.
        Excludes current user, sorted alphabetically by name.
        """
        # Get current user's organization
        current_user = self.db_manager.get_creator_user_by_id(user_id)
        if not current_user:
            raise ValueError("User not found")

        org_id = current_user.get('organization_id')
        if not org_id:
            raise ValueError("User has no organization")

        # Get users in same organization (excluding current user)
        return assistant_share_store.directory(self.db_manager, org_id, user_id)

    def get_assistant_shares(self, assistant_id: int) -> List[Dict[str, Any]]:
        """
        Get list of users an assistant is shared with (sorted alphabetically)
        """
        # Check if assistant exists
        assistant = self.db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            raise ValueError("Assistant not found")

        # Get shares
        return assistant_share_store.read(self.db_manager, assistant_id)

    def _check_editor(self, assistant_id, current_user_id, recipients):
        assistant = self.db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            raise ValueError("Assistant not found")

        # Check permissions (owner, system admin, or org admin for assistant's org)
        current_user = self.db_manager.get_creator_user_by_id(current_user_id)
        if not current_user:
            raise ValueError("Current user not found")

        is_admin = self.db_manager.is_system_admin(current_user['user_email'])

        is_owner = assistant.owner == current_user['user_email']
        if not is_owner and team_owner(assistant.owner):
            raise PermissionError("Only the Team owner may manage sharing")
        
        # Check if user is org admin for the assistant's organization
        is_org_admin = False
        if not is_owner and not is_admin:
            assistant_org_id = getattr(assistant, 'organization_id', None)
            user_org_id = current_user.get('organization_id')
            if assistant_org_id and user_org_id == assistant_org_id:
                user_org_role = self.db_manager.get_user_organization_role(
                    current_user_id, assistant_org_id)
                is_org_admin = user_org_role in ('admin', 'owner')

        if not is_owner and not is_admin and not is_org_admin:
            raise PermissionError("Only owner, system admin, or organization admin can manage assistant sharing")

        # Check if sharing is enabled for organization (only when adding shares)
        if recipients and not self.check_sharing_permission(current_user_id):
            raise PermissionError("Sharing is not enabled for your organization")

    def update_assistant_shares(self, assistant_id: int, user_ids: List[int], current_user_id: int) -> List[Dict[str, Any]]:
        self._check_editor(assistant_id, current_user_id, user_ids)
        return assistant_share_store.replace(self.db_manager, assistant_id, current_user_id, user_ids, by_email=False)

    def update_assistant_shares_by_email(
        self, assistant_id: int, user_emails: List[str], current_user_id: int,
        expected_user_ids: List[int] | None = None,
    ) -> List[Dict[str, Any]]:
        self._check_editor(assistant_id, current_user_id, user_emails)
        return assistant_share_store.replace(self.db_manager, assistant_id, current_user_id, user_emails,
                                             by_email=True, expected_user_ids=expected_user_ids)

    def get_shared_assistants(self, user_id: int) -> List[Dict[str, Any]]:
        """
        Get list of assistants shared with current user
        """
        assistants = self.db_manager.get_assistants_shared_with_user(user_id)
        return assistants

    def update_user_sharing_permission(self, user_id: int, can_share: bool, admin_user_id: int) -> bool:
        """
        Admin endpoint: Toggle a user's ability to share assistants.
        Requires admin role.
        """
        import json as json_lib

        # Check if current user is admin
        admin_user = self.db_manager.get_creator_user_by_id(admin_user_id)
        if not admin_user:
            raise ValueError("Admin user not found")


        if not self.db_manager.is_system_admin(admin_user['user_email']):
            raise PermissionError("Admin access required")

        # Get target user
        target_user = self.db_manager.get_creator_user_by_id(user_id)
        if not target_user:
            raise ValueError("User not found")

        # Update user config
        user_config = target_user.get('user_config', {})
        if isinstance(user_config, str):
            try:
                user_config = json_lib.loads(user_config) if user_config else {}
            except:
                user_config = {}

        user_config['can_share'] = can_share

        # Save updated config
        success = self.db_manager.update_user_config(user_id, user_config)

        if not success:
            raise ValueError("Failed to update user permission")

        return True
