import pytest

from memory_service.core.enums import MemoryType
from memory_service.core.errors import IdentityError
from memory_service.core.identity import (
    build_identity_key,
    identity_hash,
    normalize_identity_value,
)


def test_identity_fields_are_sorted_and_normalized():
    a = build_identity_key(
        MemoryType.FACT, {"entity": "  项目Ａ ", "attribute": "目标"}
    )
    b = build_identity_key(
        MemoryType.FACT, {"attribute": "目标", "entity": "项目a"}
    )
    assert a == b
    assert a == '{"attribute": "目标", "entity": "项目a"}'


def test_normalize_identity_value_collapses_whitespace_and_case():
    assert normalize_identity_value("  Response   Style ") == "response style"
    assert normalize_identity_value("ＡＢＣ") == "abc"


def test_missing_identity_field_raises():
    with pytest.raises(IdentityError):
        build_identity_key(MemoryType.RULE, {"preference_key": "x"})


def test_identity_hash_is_stable():
    key = build_identity_key(MemoryType.PREFERENCE, {"preference_key": "tone"})
    assert identity_hash(key) == identity_hash(key)
    assert len(identity_hash(key)) == 64
