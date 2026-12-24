"""Model selection for new-assistant forms and configuration clients."""

IMAGE_UNAVAILABLE = "Image generation is not available"


def check_connector(metadata):
    """Old assistants remain readable. Require an explicit replacement to save them."""
    import json
    from fastapi import HTTPException
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return  # Unrelated legacy metadata is checked by the caller.
    if isinstance(metadata, dict) and metadata.get("connector") == "banana_img":
        raise HTTPException(422, IMAGE_UNAVAILABLE)


MODEL_ROLES = ("default", "fast")


class InvalidModelRole(ValueError):
    """The stored role and a specific model are mutually exclusive."""


def validate_model_role(metadata):
    if "model_role" not in metadata:
        return
    if metadata["model_role"] not in MODEL_ROLES:
        raise InvalidModelRole("model_role must be default or fast")
    if "connector" in metadata or "llm" in metadata:
        raise InvalidModelRole("Choose model_role or a specific connector and llm, never both")


def selection_policy(resolver, connectors):
    """Describe saved policy separately from possibly incomplete live model discovery."""
    installed = set(connectors)
    roles = {}
    for role in MODEL_ROLES:
        try:
            target = resolver.resolve_model_for_completion(available_providers=installed, model_role=role)
        except ValueError:
            roles[role] = None
            continue
        roles[role] = {"connector": target["provider"], "llm": target["model"]}
        if role == "fast":
            roles[role]["uses_default"] = target != resolver.get_small_fast_model_config()
    return {"model_roles": roles, "enabled_text_models": resolver.enabled_text_models(installed)}


def model_configuration(capabilities, form_defaults, global_default):
    connectors = capabilities.get('connectors', {})
    def models(provider):
        return connectors.get(provider, {}).get('available_llms', [])
    provider, model = global_default.get('provider', ''), global_default.get('model', '')
    available = bool(provider and model and model in models(provider))
    if available:
        selected_provider, selected_model = provider, model
    else:
        selected_provider = form_defaults.get('connector', '')
        if not models(selected_provider):
            selected_provider = next((name for name in connectors if name != 'bypass' and models(name)), '')
        preferred = form_defaults.get('llm', '')
        selected_model = preferred if preferred in models(selected_provider) else next(iter(models(selected_provider)), '')
    return {
        'global_default_model': {'provider': provider, 'model': model},
        'global_default_available': available,
        'model_defaults': {'connector': selected_provider, 'llm': selected_model},
    }
