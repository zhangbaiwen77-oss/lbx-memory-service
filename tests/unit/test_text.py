from memory_service.core.text import content_digest, normalize_text


def test_normalize_text():
    assert normalize_text("  回答\n先给   结论 ") == "回答 先给 结论"


def test_content_digest_stable():
    assert content_digest("先给结论") == content_digest("先给结论")
    assert content_digest("先给结论") != content_digest("先给理由")
