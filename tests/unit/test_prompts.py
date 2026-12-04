import json

from memory_service.extraction.prompts import PROMPT_VERSION, build_user_prompt


def test_prompt_contains_version_and_payload():
    prompt = build_user_prompt("decision", {"text": "采用 SQLite"})
    assert PROMPT_VERSION == "extract-v3"
    assert "PAYLOAD_JSON:" in prompt
    assert json.loads(prompt.split("PAYLOAD_JSON:\n", 1)[1])["text"] == "采用 SQLite"


def test_prompt_lists_sensitivity_and_identity_values():
    from memory_service.extraction.prompts import SYSTEM_PROMPT

    for value in (
        "public",
        "internal",
        "confidential",
        "restricted",
        "preference_key",
        "rule_key",
        "decision_key",
        "problem_signature",
        "resource_type",
    ):
        assert value in SYSTEM_PROMPT
