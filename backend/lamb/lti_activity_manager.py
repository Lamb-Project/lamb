"""
LTI Activity Manager

Business logic for the unified LTI activity endpoint.
Handles credential resolution, instructor identification,
activity configuration, and student launch.
"""

import os
import re
import hmac
import hashlib
import base64
import sqlite3
import urllib.parse
from typing import Optional, Dict, List, Any, Tuple

from fastapi import HTTPException

from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from lamb.lti_oauth import signing_key as oauth_signing_key


logger = get_logger(__name__, component="LTI_ACTIVITY")


class LtiActivityManager:
    """Manages the unified LTI activity lifecycle."""

    def __init__(self):
        self.db_manager = LambDatabaseManager()

    # =========================================================================
    # Credential Resolution
    # =========================================================================

    def get_lti_credentials(self) -> Tuple[Optional[str], Optional[str]]:
        """
        Get global LTI consumer key and secret.
        DB overrides .env.
        """
        db_config = self.db_manager.get_lti_global_config()
        if db_config:
            return db_config['oauth_consumer_key'], db_config['oauth_consumer_secret']

        key = os.getenv('LTI_GLOBAL_CONSUMER_KEY', 'lamb')
        secret = os.getenv('LTI_GLOBAL_SECRET') or os.getenv('LTI_SECRET')
        if secret:
            return key, secret
        return None, None

    # =========================================================================
    # OAuth 1.0 Signature
    # =========================================================================

    def validate_oauth_signature(self, post_data: dict, http_method: str,
                                  base_url: str) -> bool:
        """
        Validate OAuth 1.0 HMAC-SHA1 signature using global LTI credentials.
        Returns True if signature is valid.
        """
        _, consumer_secret = self.get_lti_credentials()
        if not consumer_secret:
            logger.error("No LTI secret configured (neither DB nor .env)")
            return False

        computed = self._compute_oauth_signature(post_data, http_method,
                                                  base_url, consumer_secret)
        received = post_data.get("oauth_signature", "")

        # The computed value is the valid signature for this request, so it never reaches the log.
        from lamb import lti_security
        if not lti_security.signatures_match(computed, received):
            logger.error("OAuth signature mismatch on a unified LTI launch")
            return False

        logger.debug("OAuth signature validated successfully")
        return True

    @staticmethod
    def _compute_oauth_signature(params: dict, http_method: str,
                                  base_url: str, consumer_secret: str,
                                  token_secret: str = "") -> str:
        """Compute OAuth 1.0 HMAC-SHA1 signature."""
        params_copy = {k: v for k, v in params.items() if k != "oauth_signature"}
        sorted_params = sorted(params_copy.items())
        encoded_params = urllib.parse.urlencode(sorted_params, quote_via=urllib.parse.quote)

        base_string = "&".join([
            http_method.upper(),
            urllib.parse.quote(base_url, safe=''),
            urllib.parse.quote(encoded_params, safe='')
        ])

        signing_key = oauth_signing_key(consumer_secret, token_secret)
        hashed = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1)
        return base64.b64encode(hashed.digest()).decode()

    # =========================================================================
    # Role Detection
    # =========================================================================

    @staticmethod
    def is_instructor(roles_str: str) -> bool:
        """Recognize whole teaching roles in the comma-separated LTI 1.1 list."""
        if not roles_str:
            return False
        from lamb.lti13.protocol import INSTRUCTOR_ROLES
        names = {"instructor", "teacher", "contentdeveloper", "administrator", "teachingassistant"}
        for role in roles_str.split(","):
            role = role.strip()
            if role in INSTRUCTOR_ROLES:
                return True
            name = re.sub(r"^urn:lti:(?:role|instrole|sysrole):ims/lis/", "", role.lower())
            if name in names or re.fullmatch(
                r"instructor[/#](?:teachingassistant|lecturer|primaryinstructor|guestinstructor)", name
            ):
                return True
        return False

    # =========================================================================
    # Instructor Identification
    # =========================================================================

    def identify_instructor(self, lms_user_id: str, lms_instance: str = "") -> List[Dict[str, Any]]:
        """
        The LAMB accounts an LTI launch may act as: the one way every LTI endpoint identifies
        an instructor.

        Identity is the LMS user, never the email the LMS sends. Only LTI creator accounts
        take part: an account that signs in with a password has nothing to do with LTI
        endpoints. The identity is the user id together with the LMS installation, because
        every LMS numbers its own users, and it is the same on LTI 1.1 and on LTI 1.3 (#579).
        `lms_instance` is what the LMS calls itself on LTI 1.1 and the handle of the session
        on LTI 1.3: the handle also limits the accounts to the organizations of its
        registration. Returns enabled accounts, possibly in several organizations. ValueError
        when the registration of an LTI 1.3 session is no longer enabled.
        """
        from lamb import lms_identity, lti_access
        from lamb.lti13.store import installation_of
        accounts = lms_identity.accounts(self.db_manager, installation_of(lms_instance, self.db_manager), lms_user_id)
        return [account for account in accounts if lti_access.organization_allowed(
            self.db_manager, account["organization_id"], lms_instance)]

    def link_identity(self, lms_user_id: str, creator_user_id: int,
                       lms_email: str = None) -> Optional[int]:
        """Store a link between an LMS identity and a Creator user."""
        return self.db_manager.create_lti_identity_link(
            lms_user_id=lms_user_id,
            creator_user_id=creator_user_id,
            lms_email=lms_email
        )

    # =========================================================================
    # Published Assistants
    # =========================================================================

    def get_published_assistants_for_instructor(
        self, creator_users: List[Dict], organization_id: int = None
    ) -> Dict[int, List[Dict[str, Any]]]:
        """
        Get published assistants grouped by organization.
        If organization_id is given, filter to that org only.
        Returns: {org_id: [assistant_dict, ...]}
        """
        result = {}
        for cu in creator_users:
            org_id = cu['organization_id']
            if organization_id and org_id != organization_id:
                continue
            assistants = self.db_manager.get_published_assistants_for_org_user(
                organization_id=org_id,
                creator_user_id=cu['id'],
                creator_user_email=cu['user_email']
            )
            if assistants:
                if org_id not in result:
                    result[org_id] = []
                result[org_id].extend(assistants)
        return result

    # =========================================================================
    # Activity Configuration
    # =========================================================================

    def configure_activity(
        self,
        resource_link_id: str,
        organization_id: int,
        assistant_ids: List[int],
        configured_by_email: str,
        configured_by_name: str = None,
        context_id: str = None,
        context_title: str = None,
        activity_name: str = None,
        chat_visibility_enabled: bool = False,
        activity_type: str = "chat",
    ) -> Optional[Dict[str, Any]]:
        """
        Create the activity DB record and assistant links.
        External resource setup (OWI groups, model permissions) is handled
        by the module's on_activity_configured() hook.
        Returns the activity dict or None on failure.
        """
        # Store in LAMB DB (owi fields empty — module fills them in)
        activity_id = self.db_manager.create_lti_activity(
            resource_link_id=resource_link_id,
            organization_id=organization_id,
            owi_group_id="",
            owi_group_name="",
            configured_by_email=configured_by_email,
            configured_by_name=configured_by_name,
            context_id=context_id,
            context_title=context_title,
            activity_name=activity_name,
            chat_visibility_enabled=chat_visibility_enabled,
            activity_type=activity_type
        )
        if not activity_id:
            logger.error(f"Failed to create LTI activity record for {resource_link_id}")
            return None

        try:
            self.db_manager.set_activity_assistants(activity_id, assistant_ids)
        except sqlite3.Error as error:
            # Students would find an activity without assistants. The instructor can try again.
            logger.error(f"Could not save the assistants of {resource_link_id}: {error}")
            self.db_manager.delete_lti_activity(activity_id)
            return None

        return self.db_manager.get_lti_activity_by_resource_link(resource_link_id)

    def reconfigure_activity(
        self,
        activity: Dict[str, Any],
        new_assistant_ids: List[int]
    ) -> Tuple[List[int], List[int]]:
        """
        Reconfigure activity's assistant selection (DB-only).
        External resource updates (OWI model permissions) are handled
        by the module's on_activity_reconfigured() hook.
        Returns (added_ids, removed_ids).
        """
        # Changing a class list must never reactivate a disabled activity.
        try:
            return self.db_manager.set_activity_assistants(activity['id'], new_assistant_ids)
        except sqlite3.Error as error:
            logger.error(f"Could not change the assistants of activity {activity['id']}: {error}")
            raise HTTPException(503, "The assistants were not changed. Try again in a moment.") from error

    # =========================================================================
    # Student / User Launch
    # =========================================================================

    @staticmethod
    def sanitize_for_email(value: str, max_length: int = 80) -> str:
        """Sanitize a string for use in email local-part."""
        sanitized = re.sub(r"[^A-Za-z0-9._-]", "_", value.strip())
        return sanitized[:max_length] if sanitized else "user"

    def generate_student_email(self, username: str, resource_link_id: str) -> str:
        """Generate synthetic email for a student in an activity."""
        safe_user = self.sanitize_for_email(username)
        safe_rlid = self.sanitize_for_email(resource_link_id, max_length=60)
        return f"{safe_user}_{safe_rlid}@lamb-lti.local"

    def determine_is_owner(self, activity: Dict[str, Any],
                            lms_user_id: str, lms_instance: str = "") -> bool:
        """
        Whether this launch is the owner of the activity: one of the LTI creator accounts the
        launch identifies (identify_instructor) is the account that set the activity up, in
        the activity's organization. The email of the launch plays no part: it changes with
        the LMS's privacy settings, and it is a statement by the LMS, not a proof.
        """
        owner_email = activity.get('owner_email')
        if not owner_email:
            return False

        try:
            accounts = self.identify_instructor(lms_user_id, lms_instance)
        except ValueError:
            return False
        return any(cu.get('user_email') == owner_email and cu.get('organization_id') == activity.get('organization_id')
                   for cu in accounts)

    # =========================================================================
    # URL helpers
    # =========================================================================

    @staticmethod
    def build_base_url(request) -> str:
        """Build the base URL for OAuth signature from request headers."""
        proto = request.headers.get("X-Forwarded-Proto", request.url.scheme)
        host = request.headers.get("Host", request.url.hostname)
        prefix = request.headers.get("X-Forwarded-Prefix", "")
        return f"{proto}://{host}{prefix}{request.url.path}"

    @staticmethod
    def get_public_base_url(request) -> str:
        """Get the public-facing base URL for LAMB."""
        public = os.getenv("LAMB_PUBLIC_BASE_URL")
        if public:
            return public
        proto = request.headers.get("X-Forwarded-Proto", request.url.scheme)
        host = request.headers.get("Host", request.url.hostname)
        prefix = request.headers.get("X-Forwarded-Prefix", "")
        return f"{proto}://{host}{prefix}"



    # =========================================================================
    # Dashboard Data (DB-only)
    # =========================================================================

    def get_dashboard_students(self, activity_id: int, page: int = 1,
                                per_page: int = 20, *, include_names: bool = True) -> Dict[str, Any]:
        """Return the learner count and, where permitted, names for the current page."""
        data = self.db_manager.get_activity_students(activity_id, page, per_page, include_names=include_names)
        students = []
        for student in data['students']:
            students.append({
                "name": student.get('user_display_name') or student.get('user_name') or '(unknown)',
                "username": student.get('user_name', ''),
                "first_access": student['created_at'],
                "last_access": student.get('last_access_at') or student['created_at'],
                "access_count": student.get('access_count', 0),
            })
        return {"students": students, "total": data['total']}

   
