import math
from dataclasses import dataclass
from datetime import datetime

from memory_service.retrieval.normalize import text_relevance

SOURCE_WEIGHTS = {
    "manual_org": 1.0,
    "trusted_source": 0.9,
    "verified_tool": 0.8,
    "user_stated": 0.7,
    "ai_inferred": 0.3,
}
EVIDENCE_WEIGHTS = {
    "verified": 1.0,
    "user_stated": 0.8,
    "planned": 0.5,
    "proposed": 0.5,
    "unverified": 0.4,
}
W_TEXT = 0.6
W_SOURCE = 0.2
W_EVIDENCE = 0.1
W_RECENCY = 0.1


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 1.5))


def _recency(effective_from: str | None, now_iso: str) -> float:
    if not effective_from:
        return 0.5
    try:
        then = datetime.fromisoformat(effective_from)
        now = datetime.fromisoformat(now_iso)
        days = max(0.0, (now - then).total_seconds() / 86400)
        return math.exp(-days / 90)
    except ValueError:
        return 0.5


def score_item(query: str, item, version, now_iso: str) -> float:
    text_score = text_relevance(query, version.normalized_content)
    if text_score <= 0:
        return 0.0
    source_score = SOURCE_WEIGHTS.get(version.source_rank, 0.3)
    evidence_score = EVIDENCE_WEIGHTS.get(version.evidence_status, 0.4)
    recency_score = _recency(version.effective_from, now_iso)
    return round(
        W_TEXT * text_score
        + W_SOURCE * source_score
        + W_EVIDENCE * evidence_score
        + W_RECENCY * recency_score,
        4,
    )


@dataclass
class ScoredItem:
    item: object
    version: object
    score: float


def select(scored: list[ScoredItem], top_k: int, token_budget: int) -> tuple[list[ScoredItem], bool]:
    scored = sorted(
        scored,
        key=lambda s: (
            s.score,
            s.version.effective_from or "",
            s.item.memory_id,
        ),
        reverse=True,
    )[:top_k]
    selected = []
    used = 0
    truncated = False
    for candidate in scored:
        cost = estimate_tokens(candidate.version.content)
        if used + cost > token_budget:
            truncated = True
            break
        selected.append(candidate)
        used += cost
    return selected, truncated
