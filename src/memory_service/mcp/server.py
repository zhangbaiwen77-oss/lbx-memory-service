import json

from mcp.server.fastmcp import FastMCP

from memory_service.service import RequestContext


def _ctx(settings, project_id=None, role="runtime") -> RequestContext:
    return RequestContext(
        tenant_id=settings.tenant_id,
        user_id=settings.user_id,
        project_id=project_id,
        application_id="mcp",
        role=role,
    )


def create_mcp_server(service, settings, role: str = "runtime") -> FastMCP:
    server = FastMCP("memory-service")

    @server.tool()
    def memory_search(query: str, project_id: str | None = None, top_k: int = 8) -> str:
        result = service.retrieve(_ctx(settings, project_id), query, ["user", "project"], top_k)
        return json.dumps(result, ensure_ascii=False)

    @server.tool()
    def memory_list(scope_type: str | None = None, limit: int = 100) -> str:
        result = service.list_memories(_ctx(settings), scope_type=scope_type, limit=limit)
        return json.dumps(result, ensure_ascii=False)

    @server.tool()
    def memory_get(memory_id: str) -> str:
        return json.dumps(service.get_memory(_ctx(settings), memory_id), ensure_ascii=False)

    @server.tool()
    def memory_delete(memory_id: str) -> str:
        return json.dumps(service.delete_my_memory(_ctx(settings), memory_id), ensure_ascii=False)

    @server.tool()
    def memory_propose(event_type: str, source_event_id: str, payload: dict,
                       project_id: str | None = None) -> str:
        result = service.propose(_ctx(settings, project_id), event_type, source_event_id, payload)
        return json.dumps(result, ensure_ascii=False)

    @server.tool()
    def knowledge_search(query: str, top_k: int = 8) -> str:
        result = service.search_knowledge(_ctx(settings), query, top_k)
        return json.dumps(result, ensure_ascii=False)

    @server.tool()
    def memory_checkpoint(task_id: str, goal: str, completed_steps: list[str] | None = None,
                          todo_blockers: list[str] | None = None,
                          key_state: dict | None = None) -> str:
        result = service.save_checkpoint(
            _ctx(settings), task_id, goal, completed_steps or [], todo_blockers or [], key_state or {}
        )
        return json.dumps(result, ensure_ascii=False)

    if role == "admin":
        @server.tool()
        def knowledge_admin_upsert(scope_id: str, entries: list[dict]) -> str:
            result = service.upsert_knowledge(_ctx(settings, role="admin"), scope_id, entries)
            return json.dumps(result, ensure_ascii=False)

        @server.tool()
        def knowledge_admin_publish(memory_id: str) -> str:
            result = service.publish_knowledge(_ctx(settings, role="admin"), memory_id)
            return json.dumps(result, ensure_ascii=False)

        @server.tool()
        def knowledge_admin_revoke(memory_id: str) -> str:
            result = service.revoke_knowledge(_ctx(settings, role="admin"), memory_id)
            return json.dumps(result, ensure_ascii=False)

    return server
