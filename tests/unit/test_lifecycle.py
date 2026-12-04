from datetime import datetime, timezone

from memory_service.core.enums import SourceRank
from memory_service.core.lifecycle import (
    Existing,
    Incoming,
    MergeAction,
    decide_merge,
)


def dt(day):
    return datetime(2026, 12, day, tzinfo=timezone.utc)


def test_create_when_nothing_exists():
    assert decide_merge(None, Incoming("a", SourceRank.USER_STATED, dt(1))) == MergeAction.CREATE


def test_same_content_appends_evidence():
    existing = Existing("a", SourceRank.USER_STATED, dt(1))
    assert decide_merge(existing, Incoming("a", SourceRank.AI_INFERRED, dt(2))) == MergeAction.APPEND_EVIDENCE


def test_more_trusted_source_creates_new_version_even_if_older():
    existing = Existing("a", SourceRank.AI_INFERRED, dt(3))
    assert decide_merge(existing, Incoming("b", SourceRank.USER_STATED, dt(1))) == MergeAction.NEW_VERSION


def test_same_rank_newer_creates_new_version():
    existing = Existing("a", SourceRank.USER_STATED, dt(1))
    assert decide_merge(existing, Incoming("b", SourceRank.USER_STATED, dt(2))) == MergeAction.NEW_VERSION


def test_less_trusted_source_is_rejected():
    existing = Existing("a", SourceRank.USER_STATED, dt(1))
    assert decide_merge(existing, Incoming("b", SourceRank.AI_INFERRED, dt(2))) == MergeAction.REJECT_LOW_RANK


def test_same_rank_same_time_conflicts():
    existing = Existing("a", SourceRank.USER_STATED, dt(1))
    assert decide_merge(existing, Incoming("b", SourceRank.USER_STATED, dt(1))) == MergeAction.CONFLICT
