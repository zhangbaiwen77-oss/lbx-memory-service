from enum import StrEnum


class ScopeType(StrEnum):
    USER = "user"
    PROJECT = "project"
    ORG = "org"


class MemoryType(StrEnum):
    PREFERENCE = "preference"
    FACT = "fact"
    RULE = "rule"
    DECISION = "decision"
    PROGRESS = "progress"
    EXPERIENCE = "experience"
    RESOURCE = "resource"


class Status(StrEnum):
    CANDIDATE = "candidate"
    ACTIVE = "active"
    CONFLICTED = "conflicted"
    EXPIRED = "expired"
    DELETED = "deleted"
    REJECTED = "rejected"


class VersionStatus(StrEnum):
    CURRENT = "current"
    SUPERSEDED = "superseded"
    CONFLICT = "conflict"


class PublicationStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    REVOKED = "revoked"


class EvidenceStatus(StrEnum):
    USER_STATED = "user_stated"
    PLANNED = "planned"
    PROPOSED = "proposed"
    UNVERIFIED = "unverified"
    VERIFIED = "verified"


class SourceRank(StrEnum):
    MANUAL_ORG = "manual_org"
    TRUSTED_SOURCE = "trusted_source"
    VERIFIED_TOOL = "verified_tool"
    USER_STATED = "user_stated"
    AI_INFERRED = "ai_inferred"


class GenerationMode(StrEnum):
    AUTO_EXTRACT = "auto_extract"
    MANUAL_IMPORT = "manual_import"


class SensitivityLevel(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class EventType(StrEnum):
    TURN_EVIDENCE = "turn_evidence"
    PHASE_COMPLETED = "phase_completed"
    DECISION = "decision"
    EXPLICIT_REMEMBER = "explicit_remember"
    CORRECTION = "correction"
    TOOL_VERIFIED = "tool_verified"
    SESSION_CHECKPOINT = "session_checkpoint"


DISTILL_EVENT_TYPES = frozenset(
    {
        EventType.PHASE_COMPLETED,
        EventType.DECISION,
        EventType.EXPLICIT_REMEMBER,
        EventType.CORRECTION,
        EventType.TOOL_VERIFIED,
    }
)
