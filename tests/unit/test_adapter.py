import json

import httpx

from integrations.openclaw.adapter import AdapterConfig, MemoryClient


def config():
    return AdapterConfig(
        service_url="http://service",
        runtime_token="rt",
        user_id="local-user",
        default_project_id="proj-a",
    )


def test_recall_returns_items():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer rt"
        return httpx.Response(200, json={"items": [{"memory_id": "m1", "content": "先给结论"}]})

    client = MemoryClient(config(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.recall("回答风格")[0]["memory_id"] == "m1"


def test_recall_degrades_to_empty_on_server_error():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    client = MemoryClient(config(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.recall("回答风格") == []


def test_propose_sends_trusted_context():
    captured = {}

    def handler(request):
        captured["json"] = json.loads(request.content)
        return httpx.Response(202, json={"event_id": "e1", "status": "pending"})

    client = MemoryClient(config(), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    result = client.propose("turn_evidence", "src-1", {"text": "证据"})
    assert result["event_id"] == "e1"
    assert captured["json"]["user_id"] == "local-user"
    assert captured["json"]["project_id"] == "proj-a"
    assert captured["json"]["agent_id"] == "openclaw-agent"
