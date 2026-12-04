from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from memory_service.core.enums import SourceRank

_RANK = {
    SourceRank.AI_INFERRED: 1,
    SourceRank.USER_STATED: 2,
    SourceRank.VERIFIED_TOOL: 3,
    SourceRank.TRUSTED_SOURCE: 4,
    SourceRank.MANUAL_ORG: 5,
}


class MergeAction(StrEnum):
    CREATE = "create"
    APPEND_EVIDENCE = "append_evidence"
    NEW_VERSION = "new_version"
    CONFLICT = "conflict"
    REJECT_LOW_RANK = "reject_low_rank"


@dataclass(frozen=True)
class Existing:
    normalized_content: str
    source_rank: SourceRank
    effective_from: datetime


@dataclass(frozen=True)
class Incoming:
    normalized_content: str
    source_rank: SourceRank
    effective_from: datetime


def rank_of(source_rank: SourceRank) -> int:
    return _RANK[source_rank]


def decide_merge(existing: Existing | None, incoming: Incoming) -> MergeAction:
    if existing is None:
        return MergeAction.CREATE
    if existing.normalized_content == incoming.normalized_content:
        return MergeAction.APPEND_EVIDENCE

    existing_rank = rank_of(existing.source_rank)
    incoming_rank = rank_of(incoming.source_rank)
    if incoming_rank > existing_rank:
        return MergeAction.NEW_VERSION
    if incoming_rank < existing_rank:
        return MergeAction.REJECT_LOW_RANK

    if incoming.effective_from > existing.effective_from:
        return MergeAction.NEW_VERSION
    if incoming.effective_from < existing.effective_from:
        return MergeAction.REJECT_LOW_RANK
    return MergeAction.CONFLICT
