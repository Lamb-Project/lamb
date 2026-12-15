"""
Creator User Service

Encapsulates all business logic for creator user management.
This service is used by both the creator_interface API and internal operations.
"""

from typing import Any, Dict, List, Optional
from lamb.database_manager import LambDatabaseManager
from lamb.logging_config import get_logger
from lamb.login_limit import TooManyAttempts

logger = get_logger(__name__, component="SERVICE")


class CreatorUserService:
    """Service layer for creator user operations"""
    
    def __init__(self):
        self.db_manager = LambDatabaseManager()
    
    def create_user(
        self, 
        email: str, 
        name: str, 
        password: str, 
        organization_id: Optional[int] = None,
        user_type: str = "creator"
    ) -> Optional[int]:
        """
        Create a new creator user
        
        Args:
            email: User's email address
            name: User's full name
            password: User's password
            organization_id: Optional organization ID to assign user to
            user_type: Type of user ('creator' or 'end_user')
            
        Returns:
            User ID if successful, None if user already exists
            
        Raises:
            ValueError: If creation fails
        """
        try:
            # Check if user already exists
            existing_user = self.db_manager.get_creator_user_by_email(email)
            if existing_user:
                logger.warning(f"User with email {email} already exists")
                return None
            
            # Create new user (this also creates OWI user)
            user_id = self.db_manager.create_creator_user(
                user_email=email,
                user_name=name,
                password=password,
                organization_id=organization_id,
                user_type=user_type
            )
            
            if not user_id:
                raise ValueError("Failed to create creator user")
            
            logger.info(f"Created creator user {email} with ID {user_id}")
            return user_id
            
        except Exception as e:
            logger.error(f"Error creating creator user {email}: {str(e)}")
            raise ValueError(f"Failed to create user: {str(e)}")
    
    def verify_user(self, email: str, password: str) -> Optional[Dict[str, Any]]:
        """
        Verify creator user credentials using LAMB-native auth (with OWI fallback).

        Args:
            email: User's email
            password: User's password

        Returns:
            User info dict with token, name, email, role, id, user_type
            None if credentials are invalid

        Raises:
            ValueError: If account is disabled or is LTI user (no password login)
        """
        try:
            logger.info(f"Verifying creator user: {email}")

            # A limit on failed sign-ins, counted before anything is said about the account.
            from lamb import login_limit
            login_limit.check(self.db_manager, email)

            # Get creator user from database
            user = self.db_manager.get_creator_user_by_email(email)

            # --- LAMB-native password verification ---
            from lamb import auth as lamb_auth

            # An unknown address, an account that enters through its LMS and a wrong password get
            # the same answer, so the route does not tell which addresses exist or how they enter.
            password_hash = (user or {}).get('password_hash')
            if (not user or user.get('auth_provider') == 'lti_creator' or not password_hash
                    or not lamb_auth.verify_password(password, password_hash)):
                logger.warning(f"Failed sign-in for {email}")
                login_limit.record_failure(self.db_manager, email)
                return None

            # Only someone who holds the password learns that the account is disabled.
            if not user.get('enabled', True):
                logger.warning(f"Disabled user {email} attempted login")
                raise ValueError("Account has been disabled. Please contact your administrator.")

            # End users sign in only where the installation allows it (decision 32).
            import config
            if user.get('user_type') == 'end_user' and not config.LAMB_ALLOW_END_USER_PASSWORD_SIGNIN:
                logger.warning(f"End user {email} attempted password sign-in, which this installation does not allow")
                raise ValueError("Signing in with a password is not enabled on this LAMB. Open your course activity from your LMS.")

            login_limit.clear(self.db_manager, email)
            user_role = user.get('role', 'user')

            # Generate LAMB JWT
            auth_token = lamb_auth.create_token({
                "sub": str(user["id"]),
                "email": user["email"],
                "role": user_role,
                **({"scope": "direct_chat"} if user.get("user_type") == "end_user" else {})
            })

            logger.info(f"User {email} verified successfully with role: {user_role}")

            # Return user info
            return {
                "token": auth_token,
                "name": user["name"],
                "email": user["email"],
                "role": user_role,
                "id": user["id"],
                "user_type": user.get("user_type", "creator"),
                "auth_provider": user.get("auth_provider", "password")
            }

        except TooManyAttempts:
            raise
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"Error verifying creator user {email}: {str(e)}")
            raise ValueError(f"Failed to verify user: {str(e)}")
    
    def check_user_exists(self, email: str) -> Optional[int]:
        """
        Check if a creator user exists by email
        
        Args:
            email: User's email address
            
        Returns:
            User ID if exists, None otherwise
        """
        try:
            user = self.db_manager.get_creator_user_by_email(email)
            if user:
                return user['id']
            return None
            
        except Exception as e:
            logger.error(f"Error checking creator user {email}: {str(e)}")
            raise ValueError(f"Failed to check user: {str(e)}")
    
    def list_users(self) -> List[Dict[str, Any]]:
        """
        Get a list of all creator users
        
        Returns:
            List of user dicts with id, email, name, user_config
            
        Raises:
            ValueError: If retrieval fails
        """
        try:
            users = self.db_manager.get_creator_users()
            if users is None:
                raise ValueError("Failed to retrieve creator users")
            return users
            
        except Exception as e:
            logger.error(f"Error listing creator users: {str(e)}")
            raise ValueError(f"Failed to list users: {str(e)}")
    
    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """
        Get creator user by email
        
        Args:
            email: User's email address
            
        Returns:
            User dict if found, None otherwise
        """
        try:
            return self.db_manager.get_creator_user_by_email(email)
        except Exception as e:
            logger.error(f"Error getting user by email {email}: {str(e)}")
            return None
    
    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        """
        Get creator user by ID
        
        Args:
            user_id: User's ID
            
        Returns:
            User dict if found, None otherwise
        """
        try:
            # Note: database_manager doesn't have get_creator_user_by_id,
            # so we get all users and filter (or add the method to db_manager)
            users = self.db_manager.get_creator_users()
            if users:
                for user in users:
                    if user.get('id') == user_id:
                        return user
            return None
        except Exception as e:
            logger.error(f"Error getting user by ID {user_id}: {str(e)}")
            return None

