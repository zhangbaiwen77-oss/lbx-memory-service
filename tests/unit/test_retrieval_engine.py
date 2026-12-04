from memory_service.retrieval.engine import ScoredItem, estimate_tokens, score_item, select


def test_estimate_tokens_positive():
    assert estimate_tokens("abcd") >= 1


def test_score_prefers_verified_manual_source():
    class Item:
        memory_id = "m1"

    class Version:
        content = "公司报销制度"
        normalized_content = "公司报销制度"
        source_rank = "manual_org"
        effective_from = "2026-12-01T00:00:00+00:00"
        evidence_status = "verified"
        sensitivity_level = "internal"

    score = score_item("报销制度", Item(), Version(), "2026-12-02T00:00:00+00:00")
    assert score > 0.5


def test_score_is_zero_without_text_match():
    class Item:
        memory_id = "m1"

    class Version:
        content = "公司报销制度"
        normalized_content = "公司报销制度"
        source_rank = "manual_org"
        effective_from = "2026-12-01T00:00:00+00:00"
        evidence_status = "verified"
        sensitivity_level = "internal"

    assert score_item("完全无关的查询", Item(), Version(), "2026-12-02T00:00:00+00:00") == 0.0


class FakeItem:
    def __init__(self, memory_id):
        self.memory_id = memory_id


class FakeVersion:
    def __init__(self, memory_id, content):
        self.content = content
        self.normalized_content = content
        self.source_rank = "user_stated"
        self.effective_from = None
        self.evidence_status = "user_stated"
        self.sensitivity_level = "internal"
        self.memory_id = memory_id


def _scored(memory_id, content, score):
    return ScoredItem(FakeItem(memory_id), FakeVersion(memory_id, content), score)


def test_select_respects_top_k():
    scored = [_scored(f"m{i}", f"内容{i}", 0.5 - i * 0.01) for i in range(10)]
    selected, truncated = select(scored, 3, 100000)
    assert [s.item.memory_id for s in selected] == ["m0", "m1", "m2"]
    assert truncated is False


def test_select_stops_at_token_budget_and_flags_truncation():
    long_content = "字" * 150  # ~100 tokens each at len/1.5
    scored = [_scored(f"m{i}", long_content, 0.9 - i * 0.01) for i in range(5)]
    budget = estimate_tokens(long_content) * 2 + 5  # fits two, not three
    selected, truncated = select(scored, 5, budget)
    assert len(selected) == 2
    assert truncated is True
    used = sum(estimate_tokens(s.version.content) for s in selected)
    assert used <= budget


def test_select_fits_exactly_when_under_budget():
    scored = [_scored("m0", "短内容", 0.9)]
    selected, truncated = select(scored, 8, estimate_tokens("短内容"))
    assert [s.item.memory_id for s in selected] == ["m0"]
    assert truncated is False
