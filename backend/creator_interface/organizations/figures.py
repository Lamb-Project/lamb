"""Which models may see the figures of the Library documents of an organization."""

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from lamb.knowledge import embeddings, figures
from lamb.library import figure_descriptions

from .common import current, security

router = APIRouter()


class FigureModel(BaseModel):
    provider: Literal["", "openai", "ollama"] = Field(description="Empty for none: no figure leaves LAMB")
    model: str = Field("", max_length=200)


def _view(organization: Dict[str, Any]) -> Dict[str, Any]:
    """The choice, and the providers of the organization with the models it uses."""
    saved = embeddings.setup_of(organization).get("providers") or {}
    return {"chosen": figure_descriptions.service(organization),
            "providers": {name: saved.get(name, {}).get("models") or [] for name in embeddings.providers(organization)}}


@router.get("/org-admin/settings/figure-descriptions", tags=["Organization Admin - Settings"],
            summary="Model that describes the figures of the documents", dependencies=[Depends(security)])
async def get_figure_model(request: Request, org: Optional[str] = None):
    school = current()
    admin = await school._settings_admin(request, org)
    return _view(school.db_manager.get_organization_by_id(admin["organization_id"]))


@router.put("/org-admin/settings/figure-descriptions", tags=["Organization Admin - Settings"],
            summary="Choose the model that describes the figures, or none", dependencies=[Depends(security)])
async def set_figure_model(request: Request, choice: FigureModel, org: Optional[str] = None):
    """Try the model with a drawn number and keep it if it can read it. From then on a teacher can send it a figure."""
    school = current()
    admin = await school._settings_admin(request, org)
    identity, model = admin["organization_id"], choice.model.strip()
    if choice.provider:
        if not model:
            raise HTTPException(status_code=422, detail="model_missing")
        try:
            await figure_descriptions.check(school.db_manager.get_organization_by_id(identity), choice.provider, model)
        except embeddings.EmbeddingError as error:
            raise HTTPException(status_code=422, detail=error.problem) from error
    # Read it again: another setting may have been saved during the trial.
    config = school.db_manager.get_organization_by_id(identity).get("config") or {}
    library = config.setdefault("setups", {}).setdefault("default", {}).setdefault("library", {})
    if choice.provider:
        library[figure_descriptions.SETTING] = {"provider": choice.provider, "model": model}
    else:
        library.pop(figure_descriptions.SETTING, None)
    if not school.db_manager.update_organization_config(identity, config):
        raise HTTPException(status_code=500, detail="Failed to save the setting")
    return _view(school.db_manager.get_organization_by_id(identity))


class RetrievedImages(BaseModel):
    enabled: bool


@router.get("/org-admin/settings/retrieved-images", tags=["Organization Admin - Settings"],
            summary="Figures from fixed documents and retrieved passages", dependencies=[Depends(security)])
async def get_retrieved_images(request: Request, org: Optional[str] = None):
    school = current()
    admin = await school._settings_admin(request, org)
    return {"enabled": figures.allowed(school.db_manager.get_organization_by_id(admin["organization_id"]))}


@router.put("/org-admin/settings/retrieved-images", tags=["Organization Admin - Settings"],
            summary="Let teachers send document figures to the model", dependencies=[Depends(security)])
async def set_retrieved_images(request: Request, setting: RetrievedImages, org: Optional[str] = None):
    """A teacher still turns it on for each assistant. Off by default, and withdrawn from the next answer."""
    school = current()
    admin = await school._settings_admin(request, org)
    identity = admin["organization_id"]
    config = school.db_manager.get_organization_by_id(identity).get("config") or {}
    config.setdefault("setups", {}).setdefault("default", {}).setdefault("library", {})[figures.SETTING] = setting.enabled
    if not school.db_manager.update_organization_config(identity, config):
        raise HTTPException(status_code=500, detail="Failed to save the setting")
    return {"enabled": setting.enabled}
