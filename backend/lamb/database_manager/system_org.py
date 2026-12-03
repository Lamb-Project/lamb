"""The system organization, its startup configuration and the startup administrator.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import time
from typing import Optional, List, Dict, Any
from ..owi_bridge.owi_users import OwiUserManager
import config
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class SystemOrgMixin:
    def initialize_system_organization(self):
        """Seed missing settings; replace saved values only under an explicit flag."""
        from ..startup_configuration import StartupConfiguration
        policy = StartupConfiguration()
        org = self.get_organization_by_slug("lamb")
        # Validate before writing organization or account settings.
        lti_pair = policy.lti_credentials(self.get_lti_global_config())
        if policy.overrides["ADMIN"]:
            if not config.OWI_ADMIN_EMAIL or not config.OWI_ADMIN_PASSWORD:
                raise ValueError("ADMIN recovery requires an email and nonempty password")
            if len(config.OWI_ADMIN_PASSWORD.encode("utf-8")) > 72:
                raise ValueError("ADMIN recovery password exceeds bcrypt's 72-byte limit")
        if org:
            self.sync_system_org_with_env(org['id'], policy)
            org_id = org['id']
        else:
            org_id = self.create_system_organization(policy)
            if not org_id:
                raise RuntimeError("Could not initialize the system organization")
        if lti_pair and not self.set_lti_global_config(*lti_pair, updated_by="startup"):
            raise RuntimeError("Could not save startup LTI credentials")
        self.ensure_system_admin(org_id, recover=policy.overrides["ADMIN"])
        for group, enabled in policy.overrides.items():
            if enabled:
                logger.info("Startup override enabled: %s (reapplies until disabled)", group)

    def ensure_system_admin(self, system_org_id: int, recover=False):
        """Bootstrap missing accounts; preserve existing account policy by default.

        Recovery preserves existing names and organization membership. The target
        becomes system admin and admin of its own organization; former admins are
        untouched. Only explicit recovery resets existing passwords/enabled state.
        """
        mirror = OwiUserManager()
        admin = self.get_creator_user_by_email(config.OWI_ADMIN_EMAIL)
        created = not admin
        if created:
            user_id = self.create_creator_user(
                config.OWI_ADMIN_EMAIL, config.OWI_ADMIN_NAME,
                config.OWI_ADMIN_PASSWORD, organization_id=system_org_id)
            if not user_id:
                raise RuntimeError("Could not create the designated LAMB administrator")
            admin = self.get_creator_user_by_email(config.OWI_ADMIN_EMAIL)
        if not recover and not created:
            return
        if recover:
            self._recover_startup_admin(admin, mirror)
        else:
            if not self.update_creator_user_role(config.OWI_ADMIN_EMAIL, "admin"):
                raise RuntimeError("Could not set the initial administrator role")
            owi = mirror.get_user_by_email(config.OWI_ADMIN_EMAIL)
            if not owi:
                owi = mirror.create_user(config.OWI_ADMIN_NAME, config.OWI_ADMIN_EMAIL,
                                         config.OWI_ADMIN_PASSWORD, "admin")
            if not owi:
                logger.warning("Open WebUI administrator mirror unavailable during initial setup")
            elif owi.get("role") != "admin" and not mirror.update_user_role_by_email(
                    config.OWI_ADMIN_EMAIL, "admin"):
                logger.warning("Could not set the initial Open WebUI administrator role")
        organization_id = admin.get("organization_id") or system_org_id
        if self.get_user_organization_role(admin['id'], organization_id) != "admin":
            if not self.assign_organization_role(organization_id, admin['id'], "admin"):
                raise RuntimeError("Could not set the administrator organization role")

    def _recover_startup_admin(self, admin, mirror):
        """Write both password hashes in one attached SQLite transaction.

        SQLite rolls back both on an ordinary SQL failure. With WAL, a host crash
        is not guaranteed atomic across attached databases; recovery is repeatable
        on the next startup. No network call or long-running work in the write.
        """
        from ..auth import hash_password
        hashed = hash_password(config.OWI_ADMIN_PASSWORD)
        owi = mirror.get_user_by_email(config.OWI_ADMIN_EMAIL)
        if not owi:
            owi = mirror.create_user(admin['name'], config.OWI_ADMIN_EMAIL,
                                     config.OWI_ADMIN_PASSWORD, "admin")
        if not owi:
            raise RuntimeError("Could not create the recovery Open WebUI account")
        connection = self.get_connection()
        if connection is None:
            raise RuntimeError("Could not open administrator recovery transaction")
        try:
            connection.execute("ATTACH DATABASE ? AS recovery_owi", (mirror.db.db_path,))
            with connection:
                connection.execute(
                    f"UPDATE {self.table_prefix}Creator_users SET password_hash=?, "
                    "enabled=1, role='admin', auth_provider='password', updated_at=? WHERE id=?",
                    (hashed, int(time.time()), admin['id']))
                connection.execute("UPDATE recovery_owi.user SET role='admin' WHERE id=?", (owi['id'],))
                connection.execute("INSERT INTO recovery_owi.auth (id, email, password, active) "
                                   "VALUES (?, ?, ?, 1) ON CONFLICT(id) DO UPDATE SET "
                                   "password=excluded.password, active=1, email=excluded.email",
                                   (owi['id'], config.OWI_ADMIN_EMAIL, hashed))
        except Exception:
            # Never include passwords, hashes or SQL parameters in diagnostics.
            raise RuntimeError("Administrator recovery failed; password transaction rolled back") from None
        finally:
            connection.close()

    def create_system_organization(self, policy=None) -> Optional[int]:
        """Create the 'lamb' system organization from .env configuration"""
        from datetime import datetime

        config_data = {
            "version": "1.0",
            "metadata": {
                "description": "System default organization",
                "system_managed": True,
                "created_at": datetime.now().isoformat()
            },
            "setups": {
                "default": {
                    "name": "System Default",
                    "is_default": True,
                    "providers": {}
                }
            },
            "features": {},
            "limits": {
                "usage": {
                    "tokens_per_month": -1,  # -1 represents unlimited for system
                    "max_assistants": -1,
                    "storage_gb": -1
                }
            }
        }

        from ..startup_configuration import StartupConfiguration
        policy = policy or StartupConfiguration()
        config_data = policy.organization_config(config_data, self._load_assistant_defaults_from_file(), self._provider_startup_defaults())

        return self.create_organization(
            slug="lamb",
            name="LAMB System Organization",
            is_system=True,
            config=config_data
        )

    def _load_assistant_defaults_from_file(self) -> Dict[str, Any]:
        """Load assistant defaults from /backend/static/json/defaults.json"""
        import json
        from pathlib import Path

        try:
            # Try multiple possible paths
            possible_paths = [
                # backend/: lamb/database_manager/system_org.py is one level deeper than the old module
                Path(__file__).parent.parent.parent /
                "static" / "json" / "defaults.json",
                Path("/opt/lamb_v4/backend/static/json/defaults.json"),
                Path("static/json/defaults.json"),
                Path("backend/static/json/defaults.json")
            ]

            for path in possible_paths:
                if path.exists():
                    with open(path, 'r') as f:
                        data = json.load(f)
                        # Extract the config section which contains the assistant defaults
                        if 'config' in data:
                            return data['config']
                        return data

            logger.warning("defaults.json not found, using minimal defaults")
            return {
                "connector": "openai",
                "llm": "gpt-4o-mini",
                "prompt_processor": "simple_augment",
                "rag_processor": "No RAG"
            }
        except Exception as e:
            logger.error(f"Error loading assistant defaults from file: {e}")
            return {
                "connector": "openai",
                "llm": "gpt-4o-mini",
                "prompt_processor": "simple_augment",
                "rag_processor": "No RAG"
            }

    @staticmethod
    def _provider_startup_defaults():
        return {"google": {"models": [m.strip() for m in config.GEMINI_MODELS.split(",") if m.strip()],
                           "default_model": config.GEMINI_DEFAULT_MODEL}}

    def sync_system_org_with_env(self, org_id: int, policy=None):
        from ..startup_configuration import StartupConfiguration
        org = self.get_organization_by_id(org_id)
        if not org or not org.get('is_system'):
            return
        policy = policy or StartupConfiguration()
        updated = policy.organization_config(org['config'], self._load_assistant_defaults_from_file(), self._provider_startup_defaults())
        if updated != org['config'] and not self.update_organization_config(org_id, updated):
            raise RuntimeError("Could not save startup organization configuration")

    def _get_default_org_config(self) -> Dict[str, Any]:
        """Get default configuration for new organizations"""
        return {
            "version": "1.0",
            "setups": {
                "default": {
                    "name": "Default Setup",
                    "is_default": True,
                    "global_default_model": {
                        "provider": "",
                        "model": ""
                    },
                    "small_fast_model": {
                        "provider": "",
                        "model": ""
                    },
                    "providers": {},
                    "knowledge_base": {}
                }
            },
            "features": {
                "rag_enabled": True,
                "mcp_enabled": True,
                "lti_publishing": True,
                "signup_enabled": False,
                "sharing_enabled": True  # Controls if users can share assistants/resources
            },
            "limits": {
                "usage": {
                    "tokens_per_month": 1000000,
                    "max_assistants": 100,
                    "max_assistants_per_user": 10,
                    "storage_gb": 10
                }
            }
        }

    def get_system_org_config_as_baseline(self) -> Dict[str, Any]:
        """Get system organization configuration to use as baseline for new organizations"""
        system_org = self.get_organization_by_slug("lamb")
        if not system_org:
            logger.warning(
                "System organization not found, using default config")
            return self._get_default_org_config()

        # Deep copy the system config and modify it for new organizations
        import copy
        baseline_config = copy.deepcopy(system_org['config'])
        # lamb-0.8: LLM access is decided per organization (its admin sets the policy, the system
        # admin the proxy connection); never inherit the system org's switch, policy or admin key.
        baseline_config.pop('token_dealer', None)

        # Modify for non-system organizations
        baseline_config['metadata'] = {
            "description": "Organization created from system baseline",
            "system_managed": False,
            "created_from_system": True
        }

        # Set reasonable limits (not unlimited like system org)
        baseline_config['limits'] = {
            "usage": {
                "tokens_per_month": 1000000,
                "max_assistants": 100,
                "max_assistants_per_user": 10,
                "storage_gb": 10
            }
        }

        # Disable signup by default (will be configured during creation)
        if 'features' not in baseline_config:
            baseline_config['features'] = {}
        baseline_config['features']['signup_enabled'] = False
        if 'signup_key' in baseline_config['features']:
            del baseline_config['features']['signup_key']

        return baseline_config

    def get_system_org_users(self) -> List[Dict[str, Any]]:
        """Get all users from the system organization ('lamb') for admin assignment"""
        system_org = self.get_organization_by_slug("lamb")
        if not system_org:
            logger.error("System organization not found")
            return []

        return self.get_organization_users(system_org['id'])
