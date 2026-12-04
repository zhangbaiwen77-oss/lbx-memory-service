import re

from memory_service.core.text import normalize_text

_PUNCT = re.compile(r"[^\w一-鿿]+", re.UNICODE)


def compact_text(text: str) -> str:
    return _PUNCT.sub("", normalize_text(text).casefold())


def bigrams(text: str) -> set[str]:
    compact = compact_text(text)
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def text_relevance(query: str, content: str) -> float:
    q = compact_text(query)
    c = compact_text(content)
    if not q or not c:
        return 0.0
    if q in c:
        return 1.0
    q_bigrams = bigrams(q)
    if not q_bigrams:
        return 0.0
    overlap = len(q_bigrams & bigrams(c))
    return round(overlap / len(q_bigrams), 4)
