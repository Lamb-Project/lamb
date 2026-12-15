"""An LMS needs the public course activity endpoint, even behind a reverse proxy."""
import asyncio
from types import SimpleNamespace

import pytest

from creator_interface import organization_router as router


@pytest.mark.parametrize("configured, expected", [
    ("", None),
    ("https://learn.example.invalid", "https://learn.example.invalid/lamb/v1/lti/launch"),
    ("https://learn.example.invalid/tools/lamb/", "https://learn.example.invalid/tools/lamb/lamb/v1/lti/launch"),
])
@pytest.mark.parametrize("use_db", [True, False])
def test_launch_address_is_independent_of_credential_source(monkeypatch, configured, expected, use_db):
    monkeypatch.setenv("LAMB_PUBLIC_BASE_URL", configured)
    monkeypatch.setenv("LTI_GLOBAL_SECRET", "synthetic-only")
    record = {"oauth_consumer_key": "campus", "oauth_consumer_secret": "synthetic-only"}
    monkeypatch.setattr(router.db_manager, "get_lti_global_config", lambda: record if use_db else None)
    checks = []
    auth = SimpleNamespace(require_system_admin=lambda: checks.append("admin"))
    response = asyncio.run(router.get_lti_global_config(None, auth=auth))
    assert checks == ["admin"]
    assert response["source"] == ("database" if use_db else "environment")
    assert response["launch_url"] == expected
    assert response["oauth_consumer_secret_set"] is True
    assert "synthetic-only" not in repr(response)
