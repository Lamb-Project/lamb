"""
Assistant Sharing Service

Encapsulates all business logic for assistant sharing functionality.
This service handles sharing/unsharing assistants and OWI group synchronization.
"""

from typing import List, Dict, Any
from lamb.database_manager import LambDatabaseManager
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
        users = self.db_manager.get_organization_users(org_id)

        # Filter out current user and format response
        result = []
        for user in users:
            if user['id'] != user_id:
                result.append({
                    'id': user['id'],
                    'name': user['name'],
                    'email': user['email'],
                    'user_type': user.get('user_type', 'creator')
                })

        # Sort alphabetically by name
        result.sort(key=lambda u: u['name'].lower())

        return result

    def get_assistant_shares(self, assistant_id: int) -> List[Dict[str, Any]]:
        """
        Get list of users an assistant is shared with (sorted alphabetically)
        """
        # Check if assistant exists
        assistant = self.db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            raise ValueError("Assistant not found")

        # Get shares
        shares = self.db_manager.get_assistant_shares(assistant_id)

        # Format response
        result = []
        for share in shares:
            user = self.db_manager.get_creator_user_by_id(share['shared_with_user_id'])
            shared_by_user = self.db_manager.get_creator_user_by_id(share['shared_by_user_id'])

            if user and shared_by_user:
                result.append({
                    'user_id': user['id'],
                    'user_name': user['user_name'],
                    'user_email': user['user_email'],
                    'shared_at': share['shared_at'],
                    'shared_by_name': shared_by_user['user_name']
                })

        # Sort alphabetically by name
        result.sort(key=lambda s: s['user_name'].lower())

        return result

    def update_assistant_shares(self, assistant_id: int, user_ids: List[int], current_user_id: int) -> List[Dict[str, Any]]:
        """
        Update the complete share list for an assistant.
        Backend calculates additions and removals, then syncs to OWI group.
        Accepts the desired final state of shared user IDs.
        """
        # Check if assistant exists
        assistant = self.db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            raise ValueError("Assistant not found")

        # Check permissions (owner, system admin, or org admin for assistant's org)
        current_user = self.db_manager.get_creator_user_by_id(current_user_id)
        if not current_user:
            raise ValueError("Current user not found")

        is_admin = self.db_manager.is_system_admin(current_user['user_email'])

        is_owner = assistant.owner == current_user['user_email']
        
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
        if len(user_ids) > 0 and not self.check_sharing_permission(current_user_id):
            raise PermissionError("Sharing is not enabled for your organization")

        # Get current shares
        current_shares = self.db_manager.get_assistant_shares(assistant_id)
        current_user_ids = {share['shared_with_user_id'] for share in current_shares}

        # Calculate diff
        desired_user_ids = set(user_ids)
        to_add = desired_user_ids - current_user_ids
        to_remove = current_user_ids - desired_user_ids

        # Apply changes
        added = 0
        removed = 0

        for user_id in to_add:
            try:
                self.db_manager.share_assistant(assistant_id, user_id, current_user_id)
                added += 1
            except Exception as e:
                logger.error(f"Error sharing assistant {assistant_id} with user {user_id}: {e}")

        for user_id in to_remove:
            try:
                self.db_manager.unshare_assistant(assistant_id, user_id)
                removed += 1
            except Exception as e:
                logger.error(f"Error unsharing assistant {assistant_id} from user {user_id}: {e}")

        # Sync to OWI group once (single atomic operation)

        logger.info(f"Updated shares for assistant {assistant_id}: +{added}, -{removed}")

        # Return updated shares list
        return self.get_assistant_shares(assistant_id)

    def update_assistant_shares_by_email(
        self, 
        assistant_id: int, 
        user_emails: List[str], 
        current_user_id: int
    ) -> List[Dict[str, Any]]:
        """
        Update the complete share list for an assistant using user emails.
        Backend calculates additions and removals, then syncs to OWI group.
        Accepts the desired final state of shared user emails.
        """
        # Check if assistant exists
        assistant = self.db_manager.get_assistant_by_id(assistant_id)
        if not assistant:
            raise ValueError("Assistant not found")

        # Resolve emails to user IDs
        user_ids = []
        not_found_emails = []
        for email in user_emails:
            user = self.db_manager.get_creator_user_by_email(email)
            if user:
                user_ids.append(user['id'])
            else:
                not_found_emails.append(email)
        
        if not_found_emails:
            logger.warning(f"Users not found for emails: {not_found_emails}")

        # Get current shares
        current_shares = self.db_manager.get_assistant_shares(assistant_id)
        current_user_ids = {share['shared_with_user_id'] for share in current_shares}

        # Calculate diff
        desired_user_ids = set(user_ids)
        to_add = desired_user_ids - current_user_ids
        to_remove = current_user_ids - desired_user_ids

        # Apply changes
        added = 0
        removed = 0

        for uid in to_add:
            try:
                self.db_manager.share_assistant(assistant_id, uid, current_user_id)
                added += 1
            except Exception as e:
                logger.error(f"Error sharing assistant {assistant_id} with user {uid}: {e}")

        for uid in to_remove:
            try:
                self.db_manager.unshare_assistant(assistant_id, uid)
                removed += 1
            except Exception as e:
                logger.error(f"Error unsharing assistant {assistant_id} from user {uid}: {e}")

        # Sync to OWI group once (single atomic operation)

        logger.info(f"Updated shares for assistant {assistant_id}: +{added}, -{removed}")

        # Return updated shares list
        return self.get_assistant_shares(assistant_id)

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
