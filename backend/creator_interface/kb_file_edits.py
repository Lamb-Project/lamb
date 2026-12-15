"""Owner-only operations on retained KB sources. No storage paths or credentials in replies."""
from typing import Literal
import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError, model_validator


class Citation(BaseModel):
    model_config = {"extra": "forbid"}
    citation: str = Field(max_length=2000, strict=True)
    expected_citation: str | None = Field(default=None, max_length=2000, strict=True)


class UpdatedCitation(BaseModel):
    collection_id: int = Field(gt=0, strict=True)
    file_id: int = Field(gt=0, strict=True)
    chunks: int = Field(gt=0, strict=True)
    citation: str = Field(max_length=2000, strict=True)


class RebuildFile(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    expected_revision: str = Field(min_length=1, max_length=80)
    chunk_size: int = Field(ge=64, le=65536)
    chunk_overlap: int = Field(ge=0, lt=65536)
    splitter_type: Literal["RecursiveCharacterTextSplitter", "CharacterTextSplitter", "TokenTextSplitter"]

    @model_validator(mode="after")
    def check_overlap(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("Overlap must be smaller than the chunk size")
        return self


class RebuiltFile(BaseModel):
    file_id: int = Field(gt=0, strict=True)
    document_count: int = Field(gt=0, strict=True)


def available_settings(file):
    try:
        return RebuildFile.model_validate(file.get("rebuild")).model_dump()
    except ValidationError:
        return None


async def update_file(manager, auth, kb_id: int, file_id: int, body: Citation | RebuildFile):
    if not (0 < kb_id < 2**63 and 0 < file_id < 2**63):
        raise HTTPException(404, "Knowledge base file not found")
    auth.require_kb_access(str(kb_id), "owner")
    try:
        config = manager._get_kb_config_for_user(auth.user)
    except ValueError:
        raise HTTPException(503, "Knowledge Base connection is not configured") from None
    headers = manager._get_auth_headers(config["token"])
    url = f"{config['url'].rstrip('/')}/collections/{kb_id}"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            info = await client.get(url, headers=headers)
            if info.status_code == 404:
                raise HTTPException(404, "Knowledge base not found")
            info.raise_for_status()
            collection = info.json()
            if (not isinstance(collection, dict) or str(collection.get("id")) != str(kb_id)
                    or collection.get("owner") != str(auth.user["id"])):
                raise HTTPException(403, "Collection ownership could not be verified")
            if isinstance(body, RebuildFile):
                result = await client.post(f"{url}/files/{file_id}/rebuild", headers=headers,
                                           json=body.model_dump(), timeout=360.0)
            else:
                result = await client.patch(f"{url}/files/{file_id}/metadata", headers=headers,
                                            json=body.model_dump(exclude_none=True))
            if result.status_code in (404, 405):
                raise HTTPException(404, "File or file editing service unavailable")
            if result.status_code == 409:
                raise HTTPException(409, "The file has changed or its chunks are incomplete. Reload the files.")
            result.raise_for_status()
            if isinstance(body, RebuildFile):
                rebuilt = RebuiltFile.model_validate(result.json())
                if rebuilt.file_id != file_id:
                    raise ValueError("Unexpected rebuild response")
                return rebuilt
            updated = UpdatedCitation.model_validate(result.json())
            if (updated.collection_id != kb_id or updated.file_id != file_id
                    or updated.citation != body.citation.strip()):
                raise ValueError("Unexpected update response")
            return updated
    except httpx.TimeoutException:
        raise HTTPException(504, "The knowledge base did not respond. Reload before retrying.") from None
    except (httpx.HTTPError, ValidationError, ValueError):
        raise HTTPException(502, "The knowledge base could not confirm the change. Reload the files.") from None
