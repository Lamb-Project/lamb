"""Effective OpenAI settings shared by completion, discovery and administration."""

import config as app_config


def effective_openai_config(saved):
    """Resolve the optional endpoint without inheriting keys or enablement.

    A blank legacy endpoint means the deployment default, as documented by the
    organization form. A cleared key or explicit disable must remain unchanged.
    Resolve on a copy: reading/completing must not rewrite organization settings.
    """
    effective = dict(saved or {})
    endpoint = (effective.get("base_url") or "").strip()
    effective["base_url"] = (endpoint or app_config.OPENAI_BASE_URL).rstrip("/")
    return effective
