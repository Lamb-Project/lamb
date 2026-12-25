"""The embedding model that an organization uses for its new Knowledge Bases."""

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from lamb.knowledge import embeddings

from .common import current, security

router = APIRouter()


class EmbeddingChoice(BaseModel):
    provider: Literal["openai", "ollama"]
    model: str = Field("", max_length=200, description="Empty for the usual model of the provider")


def _view(organization: Dict[str, Any]) -> Dict[str, Any]:
    try:
        found = embeddings.choose(organization)
        chosen = {"provider": found["provider"], "model": found["model"]}
    except embeddings.EmbeddingError:
        chosen = None
    return {"chosen": chosen, "providers": embeddings.providers(organization)}


@router.get("/org-admin/settings/embeddings", tags=["Organization Admin - Settings"],
            summary="Embedding model of the new Knowledge Bases", dependencies=[Depends(security)])
async def get_embeddings(request: Request, org: Optional[str] = None):
    """The choice, and the providers of the organization that can be chosen, with their usual model."""
    school = current()
    admin = await school._settings_admin(request, org)
    return _view(school.db_manager.get_organization_by_id(admin["organization_id"]))


@router.put("/org-admin/settings/embeddings", tags=["Organization Admin - Settings"],
            summary="Choose the embedding model of the new Knowledge Bases", dependencies=[Depends(security)])
async def set_embeddings(request: Request, choice: EmbeddingChoice, org: Optional[str] = None):
    """Try the model with one word and keep it if it answers. Each existing Knowledge Base keeps its own."""
    school = current()
    admin = await school._settings_admin(request, org)
    identity = admin["organization_id"]
    model = choice.model.strip() or embeddings.DEFAULT_MODELS[choice.provider]
    try:
        await embeddings.embed(str(identity), embeddings.profile(choice.provider, model), ["LAMB"], timeout=60)
    except embeddings.EmbeddingError as error:
        raise HTTPException(status_code=422, detail=error.problem) from error
    # Read it again: another setting may have been saved during the trial.
    organization = school.db_manager.get_organization_by_id(identity)
    config = organization.get("config") or {}
    config.setdefault("setups", {}).setdefault("default", {})["embeddings"] = {
        "provider": choice.provider, "model": model}
    if not school.db_manager.update_organization_config(identity, config):
        raise HTTPException(status_code=500, detail="Failed to save the embedding model")
    return _view(school.db_manager.get_organization_by_id(identity))
