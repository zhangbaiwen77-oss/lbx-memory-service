import json

import httpx
import pytest

from memory_service.extraction.client import (
    FakeLLMClient,
    LLMPermanentError,
    LLMTransientError,
    OpenAICompatibleClient,
)


def test_openai_client_parses_json_response():
    def handler(request):
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"candidates": []})}}]
        })

    client = OpenAICompatibleClient(
        base_url="http://gateway/v1",
        api_key="key",
        model="model",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert client.complete_json("system", "user") == {"candidates": []}


def test_openai_client_retries_then_fails_on_500():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(500, json={"error": "boom"})

    client = OpenAICompatibleClient(
        base_url="http://gateway/v1",
        api_key="key",
        model="model",
        max_retries=1,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(LLMTransientError):
        client.complete_json("system", "user")
    assert calls["n"] == 2


def test_openai_client_4xx_is_permanent():
    def handler(request):
        return httpx.Response(400, json={"error": "bad request"})

    client = OpenAICompatibleClient(
        base_url="http://gateway/v1",
        api_key="key",
        model="model",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(LLMPermanentError):
        client.complete_json("system", "user")


def test_fake_client_reads_fixture_candidates():
    prompt = 'EVENT_TYPE: explicit_remember\nPAYLOAD_JSON:\n{"_fixture_candidates": [{"memory_type": "preference"}]}'
    result = FakeLLMClient().complete_json("system", prompt)
    assert result["candidates"][0]["memory_type"] == "preference"
