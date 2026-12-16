"""LEGATUS request sizing for an explicitly measured organization endpoint (#501).

The budget applies only to the exact provider, endpoint and model recorded by
its administrator. The estimator never fetches a vocabulary or contacts a model.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from string import ascii_letters, digits

import httpx

from lamb.aac.context_metrics import ContextSizeError
from lamb.completions.generation_options import generation_options

MIN_WINDOW = 32 * 1024
RECOMMENDED_WINDOW = 64 * 1024
NUMBERS = {"window", "operating_limit", "output_reserve", "reasoning_reserve"}
FIELDS = NUMBERS | {"provider", "model", "endpoint_id"}
VERSION = 1
SAMPLES = 8


def endpoint_id(provider, base_url):
    """Opaque change detector for the admin screen. Never include a key or URL in logs."""
    base = str(base_url or "").rstrip("/")
    if provider == "ollama" and base and not base.endswith("/v1"):
        base += "/v1"
    if provider == "openai" and not base:
        base = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    if base:
        try:
            # Match the SDK's host case, path escaping and default port rules.
            base = str(httpx.URL(base)).rstrip("/")
        except httpx.InvalidURL:
            # Keep the editor usable so the administrator can correct the URL.
            pass
    return hashlib.sha256(f"{provider}\n{base}".encode()).hexdigest()


def validate(value, provider, model, base_url):
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise ValueError("Supply the endpoint, model, window, operating limit and both token reserves")
    if (provider not in ("openai", "ollama") or not model or value["provider"] != provider
            or value["model"] != model or value["endpoint_id"] != endpoint_id(provider, base_url)):
        raise ValueError("The LEGATUS endpoint or model changed. Recheck the window and reserves before saving.")
    if any(type(value[k]) is not int or not 0 <= value[k] < 2**53 for k in NUMBERS):
        raise ValueError("Context settings must be nonnegative whole token counts")
    if value["window"] < MIN_WINDOW:
        raise ValueError("LEGATUS needs a configured window of at least 32768 tokens. 65536 is recommended.")
    if not 0 < value["operating_limit"] <= value["window"]:
        raise ValueError("The operating limit must be positive and within the actual window")
    if not value["output_reserve"] or value["output_reserve"] + value["reasoning_reserve"] >= value["operating_limit"]:
        raise ValueError("Reserve output tokens and leave room for input after both reserves")
    return dict(value)


def configured(settings, setup):
    """Validate the organization editor's selected model, including its inherited default."""
    current = settings if settings.get("provider") else setup.get("global_default_model") or {}
    provider = current.get("provider")
    config = setup.get("providers", {}).get(provider, {})
    if not config or config.get("enabled") is False:
        raise ValueError("Choose an enabled LEGATUS endpoint before setting its context window")
    model = current.get("model") or config.get("default_model")
    if provider == "ollama" and not config.get("base_url"):
        raise ValueError("Set the Ollama endpoint before entering its window")
    return validate(settings.get("context_budget"), provider, model, config.get("base_url"))


def _basis(kwargs):
    """Tokenizer-independent approximation of the compact request, before calibration.

    Count letter runs with a floor for long words, digit groups, spaces,
    punctuation and UTF-8 bytes separately. Include message framing and tool
    schemas. No raw text, bytes, words or vocabulary leave this function.
    """
    raw = json.dumps(kwargs, ensure_ascii=False, separators=(",", ":")).encode()
    letters = len(raw) - len(raw.translate(None, ascii_letters.encode()))
    numbers = len(raw) - len(raw.translate(None, digits.encode()))
    spaces = raw.count(b" ")
    other = len(raw) - letters - numbers - spaces
    words = sum(1 for _ in re.finditer(rb"[A-Za-z]+", raw))
    lexical = max(words, (letters + 3) // 4) + (numbers + 2) // 3 + (spaces + 3) // 4 + other
    return lexical + 8 * len(kwargs.get("messages", [])) + 32


def _identity(budget):
    value = json.dumps([VERSION, budget["endpoint_id"], budget["model"]])
    return hashlib.sha256(value.encode()).hexdigest()


def _ratios(state, budget):
    history = (state or {}).get("context_calibration")
    if not isinstance(history, dict) or history.get("key") != _identity(budget):
        return []
    samples = history.get("ratios", [])
    if not isinstance(samples, list):
        return []
    return [n for n in samples[-SAMPLES:] if type(n) is int and n > 0]


def _signature(kwargs):
    # Streaming changes transport, not the prompt. Every other option, the
    # tools and the entire earlier message sequence must be identical.
    raw = json.dumps({k: v for k, v in kwargs.items() if k not in ("stream", "stream_options")},
                     sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _prefix(state, budget, kwargs):
    saved = (state or {}).get("context_calibration")
    if not isinstance(saved, dict) or saved.get("key") != _identity(budget):
        return None
    count, tokens = saved.get("messages"), saved.get("prompt_tokens")
    messages = kwargs.get("messages", [])
    if type(count) is not int or not 0 < count <= len(messages) or type(tokens) is not int or tokens <= 0:
        return None
    prefix = {**kwargs, "messages": messages[:count]}
    if _signature(prefix) != saved.get("signature"):
        return None
    return count, tokens


def observe(state, budget, estimate, usage, kwargs=None):
    """Keep content-free usage for the same endpoint. Missing usage stays unknown."""
    if state is None or not estimate or not usage:
        return
    tokens = usage.get("prompt_tokens")
    if type(tokens) is int and tokens > 0:
        if tokens * 5 < estimate.get("prefix_prompt_tokens", 0) * 4:
            # A request containing the same prefix cannot normally shrink this much.
            # Do not train on an apparent truncation or incremental usage report.
            return
        n = estimate["basis"]
        recent = _ratios(state, budget) + [(1000 * tokens + n - 1) // n]
        saved = {"key": _identity(budget), "ratios": recent[-SAMPLES:]}
        if kwargs:
            saved.update(signature=_signature(kwargs), messages=len(kwargs["messages"]), prompt_tokens=tokens)
        state["context_calibration"] = saved


def prepare(kwargs, budget, state=None, *, base_url=None):
    """Apply the output ceiling and estimate all serialized material for this exact send."""
    if budget is None:
        return None
    if budget["model"] != kwargs.get("model"):
        raise ValueError("LEGATUS context settings refer to a different model")
    if base_url is not None and endpoint_id(budget["provider"], base_url) != budget["endpoint_id"]:
        raise ValueError("LEGATUS context settings refer to a different endpoint")
    reserve = budget["output_reserve"] + budget["reasoning_reserve"]
    # Preserve a caller's smaller bound for a short utility request.
    if "max_tokens" not in kwargs and "max_completion_tokens" not in kwargs:
        kwargs.update(generation_options(kwargs["model"], base_url=base_url, max_tokens=reserve))
    for key in ("max_tokens", "max_completion_tokens"):
        if key in kwargs:
            kwargs[key] = min(kwargs[key], reserve)
    basis = _basis(kwargs)
    samples = _ratios(state, budget)
    # Reserve 15% above the greater of the initial estimate and the highest
    # recent measured ratio. Cheap requests must not shrink the next safety margin.
    multiplier = max([1000, *samples])
    estimated = (basis * multiplier * 115 + 99999) // 100000
    prefix = _prefix(state, budget, kwargs)
    if prefix:
        count, known = prefix
        new = kwargs["messages"][count:]
        tail = _basis({"messages": new}) if new else 0
        # Apply 10% headroom to a measured prefix. The new suffix still has
        # the full uncertainty margin. Discount at most half the initial estimate.
        estimated = max((estimated + 1) // 2, (known * 110 + 99) // 100
                        + (tail * multiplier * 115 + 99999) // 100000)
    return {"version": VERSION, "basis": basis, "estimate": estimated,
            "prefix_prompt_tokens": prefix[1] if prefix else 0,
            "samples": len(samples), "estimated_total": estimated + reserve,
            "allowed": estimated + reserve <= budget["operating_limit"],
            **{name: budget[name] for name in sorted(NUMBERS)}}


class OutputLimitError(ContextSizeError):
    """An incomplete generation must not be used as approval or a callable tool."""
    code = "output_limit_reached"

    def __init__(self, state=None):
        state = state or {}
        language = state.get("response_language_policy", {}).get("effective_language", state.get("ui_language"))
        notices = {
            "en": "The model stopped at its output limit. Ask for a shorter answer. Check earlier actions before trying again.",
            "es": "El modelo ha alcanzado su límite de salida. Pide una respuesta más corta. Comprueba las acciones anteriores antes de volver a intentarlo.",
            "ca": "El model ha arribat al límit de sortida. Demana una resposta més curta. Comprova les accions anteriors abans de tornar-ho a provar.",
            "eu": "Ereduak irteera-muga gainditu du. Eskatu erantzun laburragoa. Egiaztatu aurreko ekintzak berriz saiatu aurretik.",
        }
        Exception.__init__(self, notices.get(language, notices["en"]))


class BudgetSizeError(ContextSizeError):
    """Refused locally. A model may already have completed earlier rounds."""

    def __init__(self, state=None):
        state = state or {}
        language = state.get("response_language_policy", {}).get("effective_language", state.get("ui_language"))
        notices = {
            "en": "This request was not sent. Its estimated size exceeds the configured limit. Start a new conversation and check earlier actions before trying again.",
            "es": "No se ha enviado esta petición. Su tamaño estimado supera el límite configurado. Abre otra conversación y revisa las acciones anteriores antes de volver a intentarlo.",
            "ca": "Aquesta petició no s’ha enviat. La mida estimada supera el límit configurat. Obre una conversa nova i revisa les accions anteriors abans de tornar-ho a provar.",
            "eu": "Eskaera ez da bidali. Kalkulatutako tamainak ezarritako muga gainditzen du. Hasi beste elkarrizketa bat eta egiaztatu aurreko ekintzak berriz saiatu aurretik.",
        }
        Exception.__init__(self, notices.get(language, notices["en"]))


def utility_budget(settings, provider, model, base_url):
    """Side requests use the same limit only when sent to the same configured model."""
    bound = settings.get("context_budget")
    if isinstance(bound, dict) and (provider, model) == (bound.get("provider"), bound.get("model")):
        return validate(bound, provider, model, base_url)
    return None


def guard_utility(body, target):
    limits = target.get("context_budget")
    estimate = prepare(body, limits, base_url=target.get("base_url"))
    if estimate and not estimate["allowed"]:
        raise ValueError("This request exceeds the configured model window. Use a smaller selection.")


def complete_message(response):
    if getattr(response.choices[0], "finish_reason", None) == "length":
        raise ValueError("The model stopped at its output limit. Use a smaller selection.")
    return response.choices[0].message
