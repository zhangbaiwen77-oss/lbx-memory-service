import asyncio

from memory_service.api.app import create_app
from memory_service.config import Settings
from memory_service.mcp.server import create_mcp_server


def make_service(tmp_path):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        llm_mode="fake",
    )
    app = create_app(settings, start_worker=False)
    return app.state.service, settings


def tool_names(server):
    tools = asyncio.run(server.list_tools())
    return {tool.name for tool in tools}


def test_runtime_server_registers_runtime_tools_only(tmp_path):
    service, settings = make_service(tmp_path)
    names = tool_names(create_mcp_server(service, settings, role="runtime"))
    assert {
        "memory_search", "memory_list", "memory_get", "memory_delete",
        "memory_propose", "knowledge_search", "memory_checkpoint",
    } <= names
    assert "knowledge_admin_upsert" not in names


def test_admin_server_registers_admin_tools(tmp_path):
    service, settings = make_service(tmp_path)
    names = tool_names(create_mcp_server(service, settings, role="admin"))
    assert {"knowledge_admin_upsert", "knowledge_admin_publish", "knowledge_admin_revoke"} <= names
