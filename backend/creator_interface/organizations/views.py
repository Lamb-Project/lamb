"""Public settings, organization exports and provider configuration flags."""

from typing import List, Dict, Any


# Configuration returned to the admin UI retains its shape and key status flags.
_CONFIGURED_FLAGS = {"api_key", "apikey", "api_token", "signup_key"}


_PRIVATE_CONFIG_FIELDS = _CONFIGURED_FLAGS | {
    "authorization", "credentials", "external_service_keys", "headers",
    "consumer_key", "private_key", "access_key", "secret_key",
}


def sanitize_org_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Remove stored credentials from the admin UI's configuration view."""
    def sanitize(value):
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        if not isinstance(value, dict):
            return value

        safe = {}
        for key, item in value.items():
            field = key.lower().replace("-", "_")
            if field in _CONFIGURED_FLAGS:
                safe[f"{key}_configured"] = bool(item)
            elif field not in _PRIVATE_CONFIG_FIELDS and not field.endswith(
                ("token", "secret", "password", "api_key", "apikey", "private_key", "_secret_key", "_admin_key")
            ):
                safe[key] = sanitize(item)
        return safe

    return sanitize(config)


# Export only explicitly supported settings. A mapping describes fixed fields,
# a one-element list describes a list, and a type or tuple of types describes a scalar.
_MODEL_SELECTION = {"provider": str, "model": str}


_PROVIDER_EXPORT = {"enabled": bool, "models": [str], "default_model": str}


_KB_EXPORT = {
    "embedding_model": str,
    "collection_defaults": {"chunk_size": int, "chunk_overlap": int},
}


_ORGANIZATION_EXPORT = {
    "version": str,
    "features": {
        "api_access": bool, "mcp_enabled": bool, "lti_publishing": bool,
        "rag_enabled": bool, "sharing_enabled": bool, "signup_enabled": bool,
    },
    "limits": {"usage": {
        "tokens_per_month": int, "max_assistants": int,
        "max_assistants_per_user": int, "storage_gb": (int, float),
    }},
    "metadata": {"created_from_system": bool, "system_managed": bool},
    "assistant_defaults": {
        "connector": str, "llm": str, "prompt_processor": str, "rag_processor": str,
    },
    "kb_server": _KB_EXPORT,
    "models": {"available": [str]},
}


_SETUP_EXPORT = {
    "name": str, "is_default": bool, "global_default_model": _MODEL_SELECTION,
    "small_fast_model": _MODEL_SELECTION, "knowledge_base": _KB_EXPORT,
    "library": {"allowed_import_plugins": [str]},
    "providers": {name: _PROVIDER_EXPORT for name in (
        "openai", "ollama", "anthropic", "google", "openrouter", "llm",
    )},
}


def _export_fields(value, fields):
    if not isinstance(value, dict):
        return {}

    output = {}
    for key, schema in fields.items():
        field = value.get(key)
        if isinstance(schema, dict) and isinstance(field, dict):
            output[key] = _export_fields(field, schema)
        elif isinstance(schema, list) and isinstance(field, list):
            output[key] = [item for item in field if type(item) is schema[0]]
        elif type(field) in (schema if isinstance(schema, tuple) else (schema,)):
            output[key] = field
    return output


def export_org_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Project saved settings onto the public export format."""
    exported = _export_fields(config, _ORGANIZATION_EXPORT)
    setups = config.get("setups") if isinstance(config, dict) else None
    if isinstance(setups, dict):
        exported["setups"] = {
            name: _export_fields(setup, _SETUP_EXPORT)
            for name, setup in setups.items()
            if isinstance(setup, dict)
        }
    return exported


def sanitize_organization(org: Dict[str, Any]) -> Dict[str, Any]:
    """
    SECURITY: Sanitize a full organization object before sending to frontend.

    Args:
        org: Raw organization dict with config field

    Returns:
        Organization dict with sanitized config
    """
    import copy

    if not org or not isinstance(org, dict):
        return org

    safe_org = copy.deepcopy(org)

    if 'config' in safe_org:
        safe_org['config'] = sanitize_org_config(safe_org['config'])

    return safe_org


def sanitize_organizations_list(orgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    SECURITY: Sanitize a list of organization objects.

    Args:
        orgs: List of raw organization dicts

    Returns:
        List of organization dicts with sanitized configs
    """
    return [sanitize_organization(org) for org in orgs]
