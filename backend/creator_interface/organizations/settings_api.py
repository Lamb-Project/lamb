"""Model catalogs and organization defaults."""

from fastapi import APIRouter, HTTPException, Depends, Request
from typing import Optional
from lamb.completions import ollama_context
from .common import current, logger, security
from .schemas import OrgAdminApiSettings


router = APIRouter()


@router.get(
    "/org-admin/settings/api",
    tags=["Organization Admin - Settings"],
    summary="Get API Settings",
    description="Get current API configuration for the organization",
    dependencies=[Depends(security)]
)
async def get_api_settings(request: Request, org: Optional[str] = None):
    """Get organization API settings"""
    school = current()
    import config as app_config
    from lamb.completions.provider_config import effective_openai_config
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        organization = admin_info['organization']

        config = organization.get('config', {})
        setups = config.get('setups', {})
        default_setup = setups.get('default', {})
        providers = default_setup.get('providers', {})

        # Get API status to show available models
        from ..api_status_checker import check_organization_api_status
        try:
            api_status = await check_organization_api_status(config)
        except Exception as e:
            logger.error(f"Error checking API status for settings: {e}")
            api_status = {"providers": {}}

        # Get currently selected models and default models for each provider
        selected_models = {}
        default_models = {}
        available_models = {}

        for provider_name, provider_status in api_status.get("providers", {}).items():
            if provider_status.get("status") == "working":
                available_models[provider_name] = provider_status.get("models", [])

                # Get selected models from provider config
                provider_config = providers.get(provider_name, {})
                selected_models[provider_name] = provider_config.get("models", [])

                # If no models are explicitly selected, default to all available
                if not selected_models[provider_name] and available_models[provider_name]:
                    selected_models[provider_name] = available_models[provider_name].copy()

                # Get default model from provider config
                default_models[provider_name] = provider_config.get("default_model", "")

        # Get global model configurations
        global_default_model = default_setup.get('global_default_model', {})
        small_fast_model = default_setup.get('small_fast_model', {})

        return {
            "openai_api_key_set": bool(providers.get('openai', {}).get('api_key')),
            "openai_base_url": effective_openai_config(providers.get('openai'))['base_url'],
            "openai_default_base_url": effective_openai_config({})['base_url'],
            "openai_base_url_is_default": not bool((providers.get('openai', {}).get('base_url') or '').strip()),
            "ollama_base_url": providers.get('ollama', {}).get('base_url') or app_config.OLLAMA_BASE_URL,
            "ollama_context_default": ollama_context.DEFAULT_WINDOW,
            "ollama_context_windows": ollama_context.configured_windows(providers.get("ollama", {})),
            "available_models": available_models,
            "selected_models": selected_models,
            "default_models": default_models,
            "global_default_model": global_default_model,
            "small_fast_model": small_fast_model,
            "api_status": api_status
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting API settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


def _apply_provider_models(config: dict, providers: dict, settings: OrgAdminApiSettings) -> None:
    """Apply partial provider settings without replacing an omitted catalog."""
    selections = settings.selected_models or {}
    for name, models in selections.items():
        providers.setdefault(name, {})["models"] = models
        logger.info("Updated %s enabled models: %d models selected", name, len(models))

    if settings.default_models is None:
        return

    for name, requested in settings.default_models.items():
        provider = providers.setdefault(name, {})
        # Use the saved selection when this request sets only a default. An
        # explicit empty list has no choices. A missing list leaves discovery
        # to the provider, as in get_api_settings.
        enabled = provider.get("models")
        if requested and enabled is not None and requested not in enabled:
            requested = enabled[0] if enabled else ""
        provider["default_model"] = requested

    # Changing a provider default alone does not edit the assistant template.
    defaults = config.get("assistant_defaults") or {}
    enabled = selections.get(defaults.get("connector"))
    current = defaults.get("llm")
    if current and enabled is not None and current not in enabled:
        defaults["llm"] = enabled[0] if enabled else ""


def _apply_school_model(defaults: dict, providers: dict, name: str, choice: dict | None) -> None:
    """Apply one explicit school choice, keeping an omitted or unknown provider unchanged."""
    if choice is None:
        return
    provider = choice.get("provider", "")
    model = choice.get("model", "")
    if not provider or not model:
        defaults[name] = {"provider": "", "model": ""}
        return
    if provider not in providers:
        logger.warning("Ignoring %s for an unconfigured provider", name)
        return
    enabled = providers[provider].get("models", [])
    if model not in enabled:
        replacement = enabled[0] if enabled else ""
        logger.warning("%s: model %r is not enabled for %s. Saved %r instead.", name, model, provider, replacement)
        provider, model = (provider if enabled else ""), replacement
    defaults[name] = {"provider": provider, "model": model}


def _apply_endpoints(providers: dict, settings: OrgAdminApiSettings) -> None:
    # Update OpenAI configuration
    if settings.openai_api_key:
        if 'openai' not in providers:
            providers['openai'] = {}
        providers['openai']['api_key'] = settings.openai_api_key

    if 'openai_base_url' in settings.model_fields_set:
        if 'openai' not in providers:
            providers['openai'] = {}
        # Explicit blank restores the documented deployment default; omitted
        # fields preserve a custom endpoint during unrelated settings updates.
        providers['openai']['base_url'] = (settings.openai_base_url or '').strip().rstrip('/')
        logger.info("Updated organization OpenAI endpoint selection")

    # Update Ollama configuration
    if settings.ollama_base_url:
        if 'ollama' not in providers:
            providers['ollama'] = {}
        providers['ollama']['base_url'] = settings.ollama_base_url.rstrip('/')
        logger.info(f"Updated Ollama base URL to: {settings.ollama_base_url}")


def _apply_api_settings(config: dict, settings: OrgAdminApiSettings) -> None:
    defaults = config.setdefault("setups", {}).setdefault("default", {})
    providers = defaults.setdefault("providers", {})
    _apply_endpoints(providers, settings)
    _apply_provider_models(config, providers, settings)

    if settings.available_models is not None:
        config.setdefault("models", {})["available"] = settings.available_models
    if settings.model_limits is not None:
        config.setdefault("models", {})["limits"] = settings.model_limits

    # Apply both choices after changing the enabled models in this same save.
    _apply_school_model(defaults, providers, "global_default_model", settings.global_default_model)
    _apply_school_model(defaults, providers, "small_fast_model", settings.small_fast_model)
    if settings.ollama_context_windows is not None:
        if "ollama" in providers:
            providers["ollama"]["context_windows"] = settings.ollama_context_windows
        elif settings.ollama_context_windows:
            raise HTTPException(400, "Configure the Ollama provider before selecting context windows.")


@router.put(
    "/org-admin/settings/api",
    tags=["Organization Admin - Settings"],
    summary="Update API Settings",
    description="""Update API configuration for the organization.

Example Request:
```bash
curl -X PUT 'http://localhost:8000/creator/admin/org-admin/settings/api' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "openai_api_key": "sk-...",
  "available_models": ["gpt-4", "gpt-3.5-turbo", "gpt-4-turbo"],
  "model_limits": {
    "gpt-4": {"daily_limit": 100, "per_user_limit": 10},
    "gpt-3.5-turbo": {"daily_limit": 1000, "per_user_limit": 50}
  }
}'
```
    """,
    dependencies=[Depends(security)]
)
async def update_api_settings(request: Request, settings: OrgAdminApiSettings, org: Optional[str] = None):
    """Update organization API settings"""
    school = current()
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = school.db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']

        admin_info = await school.verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        organization = admin_info['organization']

        # Update organization configuration
        config = organization.get('config', {})
        _apply_api_settings(config, settings)

        # Save configuration
        if not school.db_manager.update_organization_config(org_id, config):
            raise HTTPException(status_code=500, detail="Failed to update API settings")

        return {"message": "API settings updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating API settings: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
