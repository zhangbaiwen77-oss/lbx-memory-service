from memory_service.extraction.pipeline import quote_matches


def test_quote_matches_normalizes_whitespace_and_case():
    assert quote_matches("回答  先给结论", "以后回答先给结论")
    assert not quote_matches("编造的话", "以后回答先给结论")
