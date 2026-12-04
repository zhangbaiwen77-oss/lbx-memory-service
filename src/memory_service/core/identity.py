import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping

from memory_service.core.enums import MemoryType
from memory_service.core.errors import IdentityError

IDENTITY_FIELDS: dict[MemoryType, tuple[str, ...]] = {
    MemoryType.PREFERENCE: ("preference_key",),
    MemoryType.FACT: ("entity", "attribute"),
    MemoryType.RULE: ("rule_key",),
    MemoryType.DECISION: ("decision_key",),
    MemoryType.PROGRESS: ("workstream",),
    MemoryType.EXPERIENCE: (
        "problem_signature",
        "environment",
        "version",
        "solution_signature",
    ),
    MemoryType.RESOURCE: ("resource_type", "resource_id", "field"),
}

_WHITESPACE = re.compile(r"\s+")


def normalize_identity_value(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    normalized = normalized.casefold()
    return _WHITESPACE.sub(" ", normalized).strip()


def build_identity_key(memory_type: MemoryType, fields: Mapping[str, str]) -> str:
    required = IDENTITY_FIELDS.get(memory_type)
    if required is None:
        raise IdentityError(f"unknown memory type: {memory_type}")
    missing = [name for name in required if not str(fields.get(name, "")).strip()]
    if missing:
        raise IdentityError(
            f"missing identity fields for {memory_type}: {', '.join(missing)}"
        )
    canonical = {
        name: normalize_identity_value(str(fields[name])) for name in sorted(required)
    }
    return json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(", ", ": "))


def identity_hash(identity_key: str) -> str:
    return hashlib.sha256(identity_key.encode("utf-8")).hexdigest()
