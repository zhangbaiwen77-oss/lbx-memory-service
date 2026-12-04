import pytest
from pydantic import ValidationError

from memory_service.extraction.schemas import Candidate, ExtractionResult


def valid_candidate(**overrides):
    data = {
        "memory_type": "preference",
        "scope_type": "user",
        "identity": {"preference_key": "response_style"},
        "content": "回答先给结论",
        "confidence": 0.95,
        "evidence_status": "user_stated",
        "evidence_quote": "以后回答先给结论",
        "sensitivity": "internal",
    }
    data.update(overrides)
    return data


def test_valid_candidate():
    result = ExtractionResult.model_validate({"candidates": [valid_candidate()]})
    assert result.candidates[0].memory_type == "preference"


def test_rejects_unknown_field():
    with pytest.raises(ValidationError):
        Candidate.model_validate({**valid_candidate(), "extra": 1})


def test_rejects_bad_confidence():
    with pytest.raises(ValidationError):
        Candidate.model_validate(valid_candidate(confidence=1.5))


def test_rejects_empty_identity_value():
    with pytest.raises(ValidationError):
        Candidate.model_validate(valid_candidate(identity={"preference_key": "  "}))


def test_maps_common_sensitivity_aliases():
    normal = Candidate.model_validate(valid_candidate(sensitivity="Normal"))
    high = Candidate.model_validate(valid_candidate(sensitivity="high"))
    assert normal.sensitivity == "internal"
    assert high.sensitivity == "confidential"
