"""Sampling support shared by assistant connectors and internal generators."""

import re
from urllib.parse import urlparse


HIGH_TEMPERATURE = 1.2
TEMPERATURE_PRESETS = {"lowest": 0, "standard": None, "high": HIGH_TEMPERATURE}


class InvalidTemperature(ValueError):
    """The API accepts a preset name rather than a numeric provider option."""


def validate_temperature(metadata):
    value = metadata.get("temperature", "standard")
    if not isinstance(value, str) or value not in TEMPERATURE_PRESETS:
        raise InvalidTemperature("temperature must be lowest, standard or high")


def accepts_temperature(model):
    """Match the model family, including endpoint prefixes and fine-tuned names."""
    name = (model or "").rsplit("/", 1)[-1].lower()
    if name.startswith("ft:"):
        name = name.split(":", 2)[1]
    return not re.match(r"^(?:gpt-[56](?:[.\-:]|$)|o[134](?:[.\-:]|$))", name)


def resolve_temperature(model, preset="standard", client=None):
    """Resolve each attempt separately. Legacy missing settings retain client behaviour."""
    if not accepts_temperature(model):
        return None
    forced = TEMPERATURE_PRESETS.get(preset) if isinstance(preset, str) else None
    return client if forced is None else forced


def generation_options(model, *, base_url=None, max_tokens=None, temperature=None):
    """Keep legacy/local sampling while avoiding reasoning-model rejections.

    These callers leave reasoning effort at the model default, so omit sampling
    for GPT-5/6 and o-series models, including dated and fine-tuned variants.
    Custom endpoints keep their legacy token field unless the model is one of
    those reasoning families. No provider or model fallback is introduced.
    """
    reasoning = not accepts_temperature(model)
    official = not base_url or urlparse(str(base_url)).hostname == "api.openai.com"
    options = {}
    if max_tokens is not None:
        field = "max_completion_tokens" if official or reasoning else "max_tokens"
        options[field] = max_tokens
    if temperature is not None and not reasoning:
        options["temperature"] = temperature
    return options
