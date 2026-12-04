"""MCP HTTP transport authentication (final-review finding I8)."""

from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings


def make_client(tmp_path):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        llm_mode="fake",
    )
    return TestClient(create_app(settings, start_worker=False))


def test_mcp_http_requires_bearer_token(tmp_path):
    client = make_client(tmp_path)
    with client:
        anonymous = client.get("/mcp")
        assert anonymous.status_code == 401
        assert anonymous.json()["error"]["code"] == "unauthorized"

        wrong = client.get("/mcp", headers={"Authorization": "Bearer wrong-token"})
        assert wrong.status_code == 401

        # A non-Bearer scheme is also rejected.
        other_scheme = client.get("/mcp", headers={"Authorization": "Basic cnQ6cnQ="})
        assert other_scheme.status_code == 401


def test_mcp_http_accepts_runtime_token(tmp_path):
    client = make_client(tmp_path)
    with client:
        authorized = client.get(
            "/mcp",
            headers={"Authorization": "Bearer rt", "Accept": "text/event-stream"},
        )
        # The MCP streamable endpoint answers with its own protocol status
        # (e.g. 400/406 for a plain GET); the only assertion is that the
        # auth layer let the request through.
        assert authorized.status_code != 401
