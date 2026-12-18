"""Common dashboard fields. Provider-specific selection and warnings stay with the probe."""

import aiohttp


def timeout():
    return aiohttp.ClientTimeout(total=10)


def unavailable(provider, error, *, configured=True, base_url=None, **details):
    result = {
        "provider": provider,
        "status": "error" if configured else "not_configured",
        "error": error,
        "models": [],
        **details,
    }
    if base_url is not None:
        result["api_base"] = base_url
    return result


def catalog(provider, base_url, models, **details):
    return {
        "provider": provider,
        "status": "working",
        "api_base": base_url,
        "models": models,
        "model_count": len(models),
        **details,
    }
