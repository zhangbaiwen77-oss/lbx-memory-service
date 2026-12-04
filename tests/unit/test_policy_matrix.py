import pytest

from memory_service.core.enums import EventType, GenerationMode, MemoryType, ScopeType
from memory_service.extraction.pipeline import ALLOWED_SCOPES
from memory_service.policies.matrix import (
    WriteMode,
    default_policy,
    hard_allowed,
    validate_policy_params,
)


def test_org_auto_is_always_rejected():
    assert not hard_allowed(ScopeType.ORG, MemoryType.FACT, GenerationMode.AUTO_EXTRACT)


def test_org_auto_impossible_for_every_type_and_event():
    """I4: org is never reachable from auto extraction, for any type/event."""
    for memory_type in MemoryType:
        assert not hard_allowed(ScopeType.ORG, memory_type, GenerationMode.AUTO_EXTRACT)
    for event_type, scopes in ALLOWED_SCOPES.items():
        assert ScopeType.ORG not in scopes, f"org leaked into {event_type}"
        for scope_type, types in scopes.items():
            assert scope_type in {ScopeType.USER, ScopeType.PROJECT}


def test_user_types_present_on_all_distill_events():
    """I4 (documented ruling): user preference/fact may be extracted from any
    distill event to support the implicit-preference threshold (spec 6.6/9.1).

    turn_evidence is included because MEMORY_DISTILL_TURN_EVIDENCE can opt it
    into distillation; session_checkpoint remains non-distillable.
    """
    user_types = {ScopeType.USER: {MemoryType.PREFERENCE, MemoryType.FACT}}
    for event_type in EventType:
        if event_type == EventType.SESSION_CHECKPOINT:
            assert event_type not in ALLOWED_SCOPES
            continue
        assert event_type in ALLOWED_SCOPES
        assert ALLOWED_SCOPES[event_type].get(ScopeType.USER) == user_types[ScopeType.USER]


def test_validate_policy_params_accepts_known_keys():
    params = {
        "enabled": False,
        "write_mode": "manual_only",
        "confidence_threshold": 0.8,
        "max_candidates_per_cycle": 5,
        "max_items": 100,
        "token_budget": 1000,
        "merge_policy": "supersede",
        "ttl_days": None,
        "conflict_action": "keep",
    }
    assert validate_policy_params(params) == params


def test_validate_policy_params_rejects_unknown_keys():
    with pytest.raises(ValueError, match="unknown policy params"):
        validate_policy_params({"confidence_threshold": 0.6, "bogus_key": 1})


def test_validate_policy_params_rejects_bad_values():
    with pytest.raises(ValueError, match="confidence_threshold"):
        validate_policy_params({"confidence_threshold": "high"})
    with pytest.raises(ValueError, match="confidence_threshold"):
        validate_policy_params({"confidence_threshold": 1.5})
    with pytest.raises(ValueError, match="write_mode"):
        validate_policy_params({"write_mode": "yolo"})
    with pytest.raises(ValueError, match="enabled"):
        validate_policy_params({"enabled": "yes"})
    with pytest.raises(ValueError, match="max_items"):
        validate_policy_params({"max_items": 0})


def test_org_manual_is_allowed():
    assert hard_allowed(ScopeType.ORG, MemoryType.FACT, GenerationMode.MANUAL_IMPORT)
    assert hard_allowed(ScopeType.ORG, MemoryType.RULE, GenerationMode.MANUAL_IMPORT)
    assert hard_allowed(ScopeType.ORG, MemoryType.RESOURCE, GenerationMode.MANUAL_IMPORT)


def test_preference_only_user():
    assert hard_allowed(ScopeType.USER, MemoryType.PREFERENCE, GenerationMode.AUTO_EXTRACT)
    assert not hard_allowed(ScopeType.PROJECT, MemoryType.PREFERENCE, GenerationMode.AUTO_EXTRACT)


def test_decision_progress_experience_only_project():
    for memory_type in (MemoryType.DECISION, MemoryType.PROGRESS, MemoryType.EXPERIENCE):
        assert hard_allowed(ScopeType.PROJECT, memory_type, GenerationMode.AUTO_EXTRACT)
        assert not hard_allowed(ScopeType.USER, memory_type, GenerationMode.AUTO_EXTRACT)
        assert not hard_allowed(ScopeType.ORG, memory_type, GenerationMode.MANUAL_IMPORT)


def test_default_policy_modes():
    assert default_policy(ScopeType.USER, MemoryType.PREFERENCE).write_mode == WriteMode.AUTO
    assert default_policy(ScopeType.ORG, MemoryType.FACT).write_mode == WriteMode.MANUAL_ONLY
    assert default_policy(ScopeType.USER, MemoryType.RULE).write_mode == WriteMode.DISABLED
