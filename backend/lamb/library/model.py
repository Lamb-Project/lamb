"""One question to a model of the organization, about a document or one of its figures."""
import asyncio
from base64 import b64encode

import httpx

from lamb.knowledge import embeddings
from lamb.knowledge.embeddings import EmbeddingError as ProviderError

REQUEST_SECONDS = 180


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(REQUEST_SECONDS, connect=10))


async def _answer(http: httpx.AsyncClient, provider: str, config: dict, model: str, rules: str, material: str,
                  picture: tuple[str, bytes] | None) -> str:
    from lamb.aac.helper_model import request_options
    from lamb.completions.ollama_context import DEFAULT_WINDOW, configured_windows

    question: dict = {"role": "user", "content": material}
    messages = [{"role": "system", "content": rules}, question]
    data = b64encode(picture[1]).decode() if picture else None
    if provider == "openai":
        if picture:
            question["content"] = [{"type": "text", "text": material},
                                   {"type": "image_url", "image_url": {"url": f"data:{picture[0]};base64,{data}"}}]
        response = await http.post(
            config["base_url"] + "/chat/completions", headers={"Authorization": f"Bearer {config['api_key']}"},
            json={"model": model, "messages": messages, **request_options(model)})
        embeddings.raise_problem(response)
        return response.json()["choices"][0]["message"]["content"]
    if picture:
        question["images"] = [data]
    window = configured_windows(config).get(model, DEFAULT_WINDOW)
    response = await http.post(config["base_url"].rstrip("/") + "/api/chat", json={
        "model": model, "messages": messages, "stream": False, "options": {"num_ctx": window}})
    embeddings.raise_problem(response)
    return response.json()["message"]["content"]


async def ask(http: httpx.AsyncClient, provider: str, config: dict, model: str, rules: str, material: str,
              picture: tuple[str, bytes] | None = None) -> str:
    """The answer, never empty. Anything else is a ``ProviderError``. ``picture`` is its type and its bytes."""
    try:
        async with asyncio.timeout(REQUEST_SECONDS):
            answer = (await _answer(http, provider, config, model, rules, material, picture)).strip()
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as error:
        raise ProviderError("unavailable", retry=not isinstance(error, httpx.InvalidURL)) from error
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
        raise ProviderError("bad_answer") from error
    if not answer:
        raise ProviderError("bad_answer")
    return answer
