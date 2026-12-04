from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "0"},
    },
}


def make_app(tmp_path):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        llm_mode="fake",
    )
    return create_app(settings, start_worker=False)


def test_mcp_streamable_http_is_served_at_mcp_with_bearer_auth(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:18737") as client:
        response = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={
                "Authorization": "Bearer rt",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
        )
        assert response.status_code == 200
        assert "result" in response.text

        unauthorized = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
        )
        assert unauthorized.status_code == 401
        assert unauthorized.json()["error"]["code"] == "unauthorized"
