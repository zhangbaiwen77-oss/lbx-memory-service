from memory_service.retrieval.normalize import bigrams, compact_text, text_relevance


def test_compact_text_removes_punctuation_and_spaces():
    assert compact_text("回答，先给 结论！") == "回答先给结论"


def test_bigrams_for_chinese():
    assert bigrams("项目管理") == {"项目", "目管", "管理"}


def test_text_relevance_exact_substring():
    assert text_relevance("先给结论", "以后回答先给结论") == 1.0


def test_text_relevance_partial_overlap():
    score = text_relevance("项目隔离测试", "项目隔离")
    assert 0 < score < 1
