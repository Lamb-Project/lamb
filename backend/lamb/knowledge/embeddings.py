"""Turn text into vectors with the organization's own provider.

A Knowledge Base records the provider and the model. The key and the address are
read from the organization for each call and are never stored with a Knowledge Base.
"""
import asyncio
import logging
from contextlib import suppress

import httpx
import numpy as np

logger = logging.getLogger(__name__)

DEFAULT_MODELS = {"openai": "text-embedding-3-small", "ollama": "nomic-embed-text"}
_BATCH = 32
_PARALLEL = 4


class EmbeddingError(Exception):
    """``problem`` is a word that Creator can translate. The text of a provider can hold private data."""

    def __init__(self, problem: str, *, retry: bool = False, status: int | None = None):
        super().__init__(problem)
        self.problem, self.retry, self.status_code = problem, retry, status


def organization_of(organization_id: str) -> dict:
    from lamb.database_manager import LambDatabaseManager
    found = LambDatabaseManager().get_organization_by_id(int(organization_id)) if str(organization_id).isdigit() else None
    if not found:
        raise EmbeddingError("not_configured")
    return found


def setup_of(organization: dict) -> dict:
    return ((organization.get("config") or {}).get("setups") or {}).get("default") or {}


def provider_of(organization: dict, name: str) -> dict | None:
    from lamb.completions.provider_config import effective_openai_config
    saved = (setup_of(organization).get("providers") or {}).get(name)
    if not saved or not saved.get("enabled", True):
        return None
    if name == "openai":
        saved = effective_openai_config(saved)
        return saved if saved.get("api_key") else None
    return saved if saved.get("base_url") else None


def providers(organization: dict) -> dict[str, str]:
    """Those that the organization can use now, with their usual model."""
    return {name: model for name, model in DEFAULT_MODELS.items() if provider_of(organization, name)}


def profile(provider: str, model: str) -> dict:
    found = {"provider": provider, "model": model}
    if model.split("/")[-1].startswith("nomic-embed-text"):
        # This model expects to be told what each text is for.
        found.update(document_prefix="search_document: ", query_prefix="search_query: ")
    return found


def choose(organization: dict) -> dict:
    """The model for a new Knowledge Base: the organization's choice, or the first provider it can use."""
    chosen = setup_of(organization).get("embeddings") or {}
    names = [chosen["provider"]] if chosen.get("provider") else list(DEFAULT_MODELS)
    for name in names:
        if name in DEFAULT_MODELS and provider_of(organization, name):
            return profile(name, chosen.get("model") or DEFAULT_MODELS[name])
    raise EmbeddingError("not_configured")


def raise_problem(response: httpx.Response) -> None:
    code = response.status_code
    if code < 400:
        return
    if code in (401, 403):
        raise EmbeddingError("key_refused", status=code)
    if code == 404:
        raise EmbeddingError("model_missing", status=code)
    if code in (408, 409, 429) or code >= 500:
        raise EmbeddingError("unavailable", retry=True, status=code)
    raise EmbeddingError("refused", status=code)


async def _request(client: httpx.AsyncClient, provider: str, config: dict, model: str, texts: list[str]) -> list:
    if provider == "openai":
        response = await client.post(
            config["base_url"] + "/embeddings", headers={"Authorization": f"Bearer {config['api_key']}"},
            json={"model": model, "input": texts, "encoding_format": "float"})
        raise_problem(response)
        rows = sorted(response.json()["data"], key=lambda row: row["index"])
        return [row["embedding"] for row in rows]
    response = await client.post(config["base_url"].rstrip("/") + "/api/embed",
                                 json={"model": model, "input": texts, "truncate": False})
    raise_problem(response)
    return response.json()["embeddings"]


def _matrix(rows: list, expected: int) -> np.ndarray:
    """Unit vectors, so that a product is the cosine. Refuse anything that would spoil the search."""
    try:
        found = np.asarray(rows, dtype=np.float32)
    except (TypeError, ValueError):
        raise EmbeddingError("bad_answer") from None
    if found.ndim != 2 or found.shape[0] != expected or not found.shape[1] or not np.isfinite(found).all():
        raise EmbeddingError("bad_answer")
    length = np.linalg.norm(found, axis=1, keepdims=True)
    if not length.all():
        raise EmbeddingError("bad_answer")
    return found / length


async def embed(organization_id: str, profile: dict, texts: list[str], *, query: bool = False,
                timeout: float = 120) -> np.ndarray:
    """One row for each text. ``timeout`` covers each request to the provider."""
    organization = await asyncio.to_thread(organization_of, organization_id)
    config = provider_of(organization, profile["provider"])
    if config is None:
        raise EmbeddingError("not_configured")
    prefix = profile.get("query_prefix" if query else "document_prefix", "")
    texts = [prefix + text for text in texts]
    batches = [texts[start:start + _BATCH] for start in range(0, len(texts), _BATCH)]
    # A local model answers one request at a time.
    gate = asyncio.Semaphore(_PARALLEL if profile["provider"] == "openai" else 1)

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10)) as client:
        async def one(batch):
            async with gate:
                try:
                    async with asyncio.timeout(timeout):
                        return _matrix(await _request(client, profile["provider"], config, profile["model"], batch),
                                       len(batch))
                except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as error:
                    raise EmbeddingError("unavailable", retry=not isinstance(error, httpx.InvalidURL)) from error
                except (KeyError, TypeError, ValueError) as error:
                    raise EmbeddingError("bad_answer") from error

        tasks = [asyncio.create_task(one(batch)) for batch in batches]
        try:
            found = await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(BaseException):
                    await task
            raise
    if len({part.shape[1] for part in found}) != 1:
        raise EmbeddingError("bad_answer")
    return np.concatenate(found)
