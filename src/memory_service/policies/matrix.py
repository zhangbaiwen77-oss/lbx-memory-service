from dataclasses import dataclass
from enum import StrEnum

from memory_service.core.enums import GenerationMode, MemoryType, ScopeType


class WriteMode(StrEnum):
    AUTO = "auto"
    MANUAL_ONLY = "manual_only"
    DISABLED = "disabled"


@dataclass(frozen=True)
class PolicyParams:
    enabled: bool = True
    write_mode: WriteMode = WriteMode.AUTO
    confidence_threshold: float = 0.6
    max_candidates_per_cycle: int = 10
    max_items: int = 1000
    token_budget: int = 200000
    merge_policy: str = "supersede"
    ttl_days: int | None = None
    conflict_action: str = "keep"


_ORG_MANUAL_TYPES = {MemoryType.FACT, MemoryType.RULE, MemoryType.RESOURCE}
_PROJECT_AUTO_TYPES = {
    MemoryType.FACT,
    MemoryType.RULE,
    MemoryType.DECISION,
    MemoryType.PROGRESS,
    MemoryType.EXPERIENCE,
    MemoryType.RESOURCE,
}


def hard_allowed(
    scope_type: ScopeType,
    memory_type: MemoryType,
    generation_mode: GenerationMode,
) -> bool:
    if scope_type == ScopeType.ORG and generation_mode == GenerationMode.AUTO_EXTRACT:
        return False
    if memory_type == MemoryType.PREFERENCE:
        return scope_type == ScopeType.USER
    if memory_type in {MemoryType.DECISION, MemoryType.PROGRESS, MemoryType.EXPERIENCE}:
        return scope_type == ScopeType.PROJECT
    if scope_type == ScopeType.USER:
        return memory_type == MemoryType.FACT
    if scope_type == ScopeType.PROJECT:
        return memory_type in _PROJECT_AUTO_TYPES
    if scope_type == ScopeType.ORG:
        return memory_type in _ORG_MANUAL_TYPES
    return False


def default_policy(scope_type: ScopeType, memory_type: MemoryType) -> PolicyParams:
    if not hard_allowed(scope_type, memory_type, GenerationMode.MANUAL_IMPORT):
        if not hard_allowed(scope_type, memory_type, GenerationMode.AUTO_EXTRACT):
            return PolicyParams(enabled=False, write_mode=WriteMode.DISABLED)
    if scope_type == ScopeType.ORG:
        return PolicyParams(write_mode=WriteMode.MANUAL_ONLY)
    return PolicyParams(write_mode=WriteMode.AUTO)


def validate_policy_params(params: dict) -> dict:
    """Validate admin-provided policy params against `PolicyParams`.

    Unknown keys and mistyped values must be rejected at the boundary: a
    poisoned policy row would otherwise raise inside the extraction worker and
    stall every event that touches it.
    """
    fields = PolicyParams.__dataclass_fields__
    unknown = sorted(set(params) - set(fields))
    if unknown:
        raise ValueError(
            f"unknown policy params: {', '.join(unknown)}; "
            f"allowed: {', '.join(sorted(fields))}"
        )
    write_modes = {mode.value for mode in WriteMode}
    for key, value in params.items():
        if key == "enabled":
            valid = isinstance(value, bool)
        elif key == "write_mode":
            valid = isinstance(value, str) and value in write_modes
        elif key == "confidence_threshold":
            valid = (
                isinstance(value, (int, float)) and not isinstance(value, bool)
                and 0.0 <= value <= 1.0
            )
        elif key in {"max_candidates_per_cycle", "max_items", "token_budget"}:
            valid = isinstance(value, int) and not isinstance(value, bool) and value > 0
        elif key == "ttl_days":
            valid = value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)
        elif key in {"merge_policy", "conflict_action"}:
            valid = isinstance(value, str) and bool(value)
        else:  # future field without an explicit rule: require a plain scalar
            valid = isinstance(value, (bool, int, float, str)) or value is None
        if not valid:
            raise ValueError(f"invalid value for policy param '{key}': {value!r}")
    return params
