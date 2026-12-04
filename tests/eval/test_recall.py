from tests.eval.run_eval import DISTRACTOR_COUNT, compute


def test_text_baseline_recall_threshold():
    result = compute()
    assert result["exact_queries"] >= 8
    # Decision threshold stays on the exact (word-overlap) query group.
    assert result["recall_at_8_exact"] >= 0.7


def test_paraphrase_recall_is_reported_not_asserted():
    """I7: paraphrase recall is the reported decision signal for embedding work;
    Phase 0 makes no claim about it (lexical baseline limitation)."""
    result = compute()
    assert result["paraphrase_queries"] >= 4
    assert isinstance(result["recall_at_8_paraphrase"], float)
    assert 0.0 <= result["recall_at_8_paraphrase"] <= 1.0


def test_eval_pool_has_distractors():
    """I7: recall@8 must be measured against a non-trivial candidate pool."""
    result = compute()
    assert result["pool_size"] >= 12 + DISTRACTOR_COUNT
