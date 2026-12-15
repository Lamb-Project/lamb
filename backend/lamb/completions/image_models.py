"""The Gemini image catalog lives under Google in organization settings."""

IMAGE_CONNECTOR = "banana_img"


def image_models(settings):
    if not isinstance(settings, dict) or not settings.get("enabled", True):
        return []
    choices = settings.get("models")
    if choices is None:
        choices = [settings.get("default_model")]
    if not isinstance(choices, (list, tuple)):
        return []
    return list(dict.fromkeys(name.strip() for name in choices if isinstance(name, str) and name.strip()))


def image_model(settings, preferred):
    """A missing image preference may use only the configured default image model."""
    catalog = image_models(settings)
    if not catalog or not str(settings.get("api_key") or "").strip():
        raise ValueError("Image generation is not configured for this organization")
    if preferred in catalog:
        return preferred
    default = settings.get("default_model")
    if default in catalog:
        return default
    raise ValueError("The organization has no available default image model")
