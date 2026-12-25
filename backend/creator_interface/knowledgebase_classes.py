from typing import Any

from pydantic import BaseModel


class KnowledgeBaseCreate(BaseModel):
    name: str
    description: str = ""


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


class KnowledgeBaseQuery(BaseModel):
    query_text: str
    plugin_params: dict[str, Any] = {}
