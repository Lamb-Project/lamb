"""Retirement preserves history. A working text default must not answer for an image assistant."""
from contextlib import closing
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from lamb.completions import main as runner
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.migrations import MigrationRunner
from tests import test_student_uploads as files
from tests.test_student_uploads import place as uploads


def test_retired_assistant_and_organization_upgrade(uploads):
    db, aid, org = uploads["db"], uploads["sees"], uploads["org"]
    p = db.table_prefix
    table = p + "assistants"
    original = db.get_organization_by_id(org)["config"]
    text = {"enabled": True, "models": ["text"], "default_model": "text"}
    setup = {"providers": {"google": {"api_key": "old-image-secret"}, "openai": text},
             "global_default_model": {"provider": "openai", "model": "text"}}
    config = {**original, "setups": {"default": setup, "other": setup}}
    with closing(db.get_connection()) as c, c:
        old, owner = c.execute(f"SELECT api_callback, owner FROM {table} WHERE id=?", (aid,)).fetchone()
        uid, previous = c.execute(f"SELECT id, user_config FROM {p}Creator_users WHERE user_email=?", (owner,)).fetchone()
        metadata = {**json.loads(old), "connector": "banana_img", "llm": "image"}
        c.execute(f"UPDATE {table} SET api_callback=? WHERE id=?", (json.dumps(metadata), aid))
        c.execute(f"UPDATE {p}Creator_users SET user_config=? WHERE id=?",
                  (json.dumps({"image_generation_access": True, "view": "list"}), uid))
        c.execute(f"UPDATE {p}organizations SET config=? WHERE id=?", (json.dumps(config), org))
    try:
        with closing(db.get_connection()) as c, c:
            for _ in range(2):
                MigrationRunner(db)._migration_59(c.cursor())
            saved = c.execute(f"SELECT config FROM {p}organizations WHERE id=?", (org,)).fetchone()[0]
            assert "old-image-secret" not in saved
            for record in json.loads(saved)["setups"].values():
                assert record["providers"] == {"openai": text}
            assert json.loads(c.execute(f"SELECT user_config FROM {p}Creator_users WHERE id=?", (uid,)).fetchone()[0]) == {"view": "list"}
            assert json.loads(c.execute(f"SELECT api_callback FROM {table} WHERE id=?", (aid,)).fetchone()[0]) == metadata
        resolver = OrganizationConfigResolver(owner)
        with pytest.raises(ValueError, match="Image generation is not available"):
            resolver.resolve_model_for_completion("image", "banana_img", {"openai"})
        with pytest.raises(HTTPException) as unavailable:
            runner.resolve_completion_config(SimpleNamespace(owner=owner), {**metadata, "model_role": "default"})
        assert unavailable.value.detail == "Image generation is not available"
        api = files.enter(uploads, "retired-image")
        chat = files.new_chat(uploads, api)
        answer, _ = files.send(uploads, api, chat, "Draw a diagram", [])
        assert answer.status_code == 503
        assert answer.json()["detail"] == "Image generation is not available"
        assert resolver.resolve_model_for_completion("text", "openai", {"openai"}) == {"provider": "openai", "model": "text"}
    finally:
        with closing(db.get_connection()) as c, c:
            c.execute(f"UPDATE {table} SET api_callback=? WHERE id=?", (old, aid))
            c.execute(f"UPDATE {p}Creator_users SET user_config=? WHERE id=?", (previous, uid))
        db.update_organization_config(org, original)
