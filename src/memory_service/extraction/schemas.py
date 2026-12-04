from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from memory_service.core.enums import (
    EvidenceStatus,
    MemoryType,
    ScopeType,
    SensitivityLevel,
)

_SENSITIVITY_ALIASES = {
    "normal": SensitivityLevel.INTERNAL,
    "low": SensitivityLevel.PUBLIC,
    "medium": SensitivityLevel.INTERNAL,
    "high": SensitivityLevel.CONFIDENTIAL,
    "private": SensitivityLevel.CONFIDENTIAL,
    "secret": SensitivityLevel.RESTRICTED,
}


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_type: MemoryType
    scope_type: ScopeType
    identity: dict[str, str]
    content: str = Field(min_length=1, max_length=8000)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_status: EvidenceStatus
    evidence_quote: str = Field(min_length=1, max_length=4000)
    sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL
    effective_from: datetime | None = None
    expire_at: datetime | None = None

    @field_validator("identity")
    @classmethod
    def _identity_values_non_empty(cls, value: dict[str, str]) -> dict[str, str]:
        if not value or any(not str(item).strip() for item in value.values()):
            raise ValueError("identity values must be non-empty")
        return value

    @field_validator("sensitivity", mode="before")
    @classmethod
    def _normalize_sensitivity(cls, value: object) -> object:
        if isinstance(value, str):
            return _SENSITIVITY_ALIASES.get(value.strip().casefold(), value)
        return value


class ExtractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidates: list[Candidate] = Field(default_factory=list)
