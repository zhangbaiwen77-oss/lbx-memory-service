from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from memory_service.core.enums import MemoryType, SensitivityLevel


class ContextIn(BaseModel):
    user_id: str | None = None
    project_id: str | None = None
    workspace_id: str | None = None
    application_id: str | None = None
    agent_id: str | None = None
    model_id: str | None = None
    request_id: str | None = None


class KnowledgeEntryIn(BaseModel):
    memory_type: MemoryType
    identity: dict[str, str]
    content: str = Field(min_length=1)
    sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL
    publication_status: Literal["draft", "published"] = "draft"
    effective_from: datetime | None = None
    expire_at: datetime | None = None
    source_id: str | None = None


class KnowledgeUpsertIn(BaseModel):
    scope_id: str | None = None
    entries: list[KnowledgeEntryIn] = Field(min_length=1, max_length=100)


class KnowledgePackageIn(BaseModel):
    name: str
    version: str
    source: str | None = None
    scope_id: str | None = None
    entries: list[KnowledgeEntryIn] = Field(min_length=1, max_length=1000)
