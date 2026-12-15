"""Private Gemini credentials and model selection for one organization."""
from contextlib import closing
import json
import time

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, SecretStr, StrictBool

from lamb.completions.image_models import image_models
from lamb.completions.image_access import default_access, google


class ImageSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    models: list[str]
    default_model: str
    api_key: SecretStr | None = None
    clear_key: StrictBool = False
    allow_by_default: StrictBool | None = None


class ImageAccess(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool | None


def status(config):
    provider = google(config)
    choices = image_models({**provider, "enabled": True})
    default = provider.get("default_model")
    saved = bool((provider.get("api_key") or "").strip())
    return {
        "enabled": bool(provider.get("enabled", saved)),
        "allow_by_default": default_access(provider),
        "has_key": saved,
        "models": choices,
        "default_model": default if default in choices else (choices[0] if choices else ""),
    }


def update(db, org_id, data):
    models = image_models({"models": data.models})
    default = data.default_model.strip()
    if any(any(c.isspace() or ord(c) < 32 for c in model) for model in models):
        raise HTTPException(422, {"code": "invalidModel"})
    if (models and default not in models) or (not models and (data.enabled or default)):
        raise HTTPException(422, {"code": "chooseDefault"})
    secret = data.api_key.get_secret_value().strip() if data.api_key else ""
    if data.clear_key and (secret or data.enabled):
        raise HTTPException(422, {"code": "disableBeforeClear"})
    if any(char.isspace() or ord(char) < 32 for char in secret):
        raise HTTPException(422, {"code": "invalidKey"})
    with closing(db.get_connection()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(f"SELECT config FROM {db.table_prefix}organizations WHERE id=?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Organization not found")
        config = json.loads(row[0] or "{}")
        providers = config.setdefault("setups", {}).setdefault("default", {}).setdefault("providers", {})
        provider = providers.setdefault("google", {})
        provider["allow_by_default"] = (data.allow_by_default if data.allow_by_default is not None
                                        else default_access(provider))
        if secret:
            provider["api_key"] = secret
        if data.clear_key:
            provider["api_key"] = ""
        if data.enabled and not (provider.get("api_key") or "").strip():
            raise HTTPException(422, {"code": "needKey"})
        provider.update(enabled=data.enabled, models=models, default_model=default)
        c.execute(f"UPDATE {db.table_prefix}organizations SET config=?, updated_at=? WHERE id=?",
                  (json.dumps(config, ensure_ascii=False), int(time.time()), org_id))
    return status(config)
