"""The organization export reports its real numbers of users, assistants and knowledge bases (#596)."""
import sqlite3
from unittest.mock import MagicMock, patch

from lamb.database_manager import LambDatabaseManager


def test_counts_are_per_organization():
    conn = sqlite3.connect(":memory:")
    for table in ("T_Creator_users", "T_assistants", "T_kb_registry"):
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, organization_id INTEGER)")
    conn.execute("ALTER TABLE T_Creator_users ADD COLUMN auth_provider TEXT")
    conn.executemany("INSERT INTO T_Creator_users (organization_id,auth_provider) VALUES (?,?)",
                     [(7, None), (7, "password"), (7, "lti_creator"), (7, "team"), (8, "password")])
    conn.executemany("INSERT INTO T_assistants (organization_id) VALUES (?)", [(7,), (8,), (8,)])
    conn.executemany("INSERT INTO T_kb_registry (organization_id) VALUES (?)", [(7,), (7,)])
    db = LambDatabaseManager.__new__(LambDatabaseManager)
    db.table_prefix = "T_"
    keep = MagicMock(wraps=conn)
    keep.close = MagicMock()
    with patch.object(LambDatabaseManager, "get_connection", return_value=keep), \
         patch.object(LambDatabaseManager, "_get_table_name", side_effect=lambda name: "T_" + name):
        assert db.count_organization_resources(7) == {"users_count": 3, "assistants_count": 1, "collections_count": 2}
        assert db.count_organization_resources(9) == {"users_count": 0, "assistants_count": 0, "collections_count": 0}


def test_export_returns_only_portable_settings(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from creator_interface import organization_router

    secrets = set()

    def secret(field):
        value = f"fixture-secret-{field}"
        secrets.add(value)
        return value

    config = {
        "version": "1.0",
        "setups": {
            "default": {
                "name": "Default",
                "providers": {
                    "openai": {
                        "models": ["gpt-4o-mini", {"token": secret("malformed-model")}],
                        "api_key": secret("openai"),
                        "base_url": f"https://example.test/v1?key={secret('url-query')}",
                    },
                    "openrouter": {"apikey": secret("openrouter")},
                    "custom": {"custom_auth": secret("unknown-provider")},
                },
                "knowledge_base": {"api_token": secret("legacy-kb")},
                "library": {
                    "api_token": secret("library-token"),
                    "external_service_keys": {"crawl": secret("crawl")},
                    "allowed_import_plugins": ["pdf"],
                },
                "small_fast_model": {"provider": "openai", "model": "gpt-4o-mini"},
            },
            "secondary": {"providers": {
                "google": {"api_key": secret("secondary-google"), "models": "invalid"},
            }},
            "invalid": secret("malformed-setup"),
        },
        "features": {"signup_key": secret("signup"), "sharing_enabled": False},
        "kb_server": {
            "api_key": secret("kb"),
            "token": secret("kb-alias"),
            "collection_defaults": {"chunk_size": 1024, "api_key": secret("embeddings")},
        },
        "token_dealer": {"proxy_admin_key": secret("token-dealer")},
        "future_integration": {"opaque": [{"value": secret("future-integration")}]},
    }
    org = {"id": 7, "name": "School", "slug": "school", "config": config}
    counts = {"users_count": 3, "assistants_count": 1, "collections_count": 2}
    auth = MagicMock()
    monkeypatch.setattr(organization_router, "_build_auth_context", lambda _: auth)
    database = MagicMock()
    database.get_organization_by_slug.return_value = org
    database.count_organization_resources.return_value = counts
    monkeypatch.setattr(organization_router, "db_manager", database)
    app = FastAPI()
    app.include_router(organization_router.router, prefix="/creator/admin")
    response = TestClient(app).get(
        "/creator/admin/organizations/school/export",
        headers={"Authorization": "Bearer test-session"},
    )

    assert response.status_code == 200
    auth.require_system_admin.assert_called_once_with()
    database.count_organization_resources.assert_called_once_with(7)
    assert all(value not in response.text for value in secrets)
    payload = response.json()
    assert payload["export_version"] == "1.0"
    assert payload["statistics"] == counts
    assert payload["organization"] == {
        "slug": "school",
        "name": "School",
        "config": {
            "version": "1.0",
            "setups": {
                "default": {
                    "name": "Default",
                    "providers": {"openai": {"models": ["gpt-4o-mini"]}, "openrouter": {}},
                    "knowledge_base": {},
                    "library": {"allowed_import_plugins": ["pdf"]},
                    "small_fast_model": {"provider": "openai", "model": "gpt-4o-mini"},
                },
                "secondary": {"providers": {"google": {}}},
            },
            "features": {"sharing_enabled": False},
            "kb_server": {"collection_defaults": {"chunk_size": 1024}},
        },
    }
    assert config["kb_server"]["api_key"] == "fixture-secret-kb"


def test_legacy_config_keeps_working_features_and_current_usage():
    from creator_interface.organization_router import export_org_config, sanitize_org_config

    active = dict(api_access=True, sharing_enabled=False, signup_enabled=True,
                  teams=True, student_uploads=False, creator_uploads=True)
    config = {
        "features": dict(active, mcp_enabled=True, rag_enabled=True, lti_publishing=True),
        "limits": {"usage": dict(tokens_per_month=1, max_assistants=2, max_assistants_per_user=1, storage_gb=3),
                   "current_usage": {"tokens_this_month": 12}},
    }
    assert export_org_config(config) == {"features": active}
    assert sanitize_org_config(config) == {
        "features": active, "limits": {"current_usage": {"tokens_this_month": 12}}
    }
    assert "rag_enabled" in config["features"] and "usage" in config["limits"]
