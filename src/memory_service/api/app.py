import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from memory_service.api.routes_admin import router as admin_router
from memory_service.api.routes_runtime import router as runtime_router
from memory_service.config import Settings
from memory_service.core.errors import MemoryError
from memory_service.mcp.server import create_mcp_server
from memory_service.service import MemoryService
from memory_service.storage import admin_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations
from memory_service.worker import Worker

logger = logging.getLogger(__name__)


class BearerTokenMiddleware:
    """Require a constant-time-checked Bearer token on HTTP requests.

    The MCP HTTP transport is network-reachable, so it must authenticate; the
    stdio transport stays unauthenticated because it already runs inside a
    local, same-user process boundary.
    """

    def __init__(self, app: ASGIApp, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in scope.get("headers", [])
            }
            provided = headers.get("authorization", "")
            expected = f"Bearer {self.token}"
            if not provided or not hmac.compare_digest(
                provided.encode("utf-8"), expected.encode("utf-8")
            ):
                response = JSONResponse(
                    {"error": {"code": "unauthorized",
                               "message": "missing or invalid bearer token",
                               "details": {}}},
                    status_code=401,
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None, start_worker: bool = True) -> FastAPI:
    settings = settings or Settings()
    db = Database(settings.db_path)
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(
            conn, settings.tenant_id, settings.user_id, settings.project_id_list, settings.org_domain
        )
    service = MemoryService(db, settings)
    worker = Worker(service, settings) if start_worker else None
    worker_running = False
    if worker is not None and not settings.llm_configured:
        logger.warning(
            "no extraction model configured (MEMORY_LLM_*); extraction worker not "
            "started and distill events stay pending; manual import/retrieve/"
            "delete/checkpoint endpoints remain available"
        )
    elif worker is not None:
        worker_running = True
    mcp_server = create_mcp_server(service, settings, role="runtime")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp_server.session_manager.run():
            if worker_running:
                worker.start()
            yield
            if worker_running:
                worker.stop()
                worker.join(timeout=5)
        db.close()

    app = FastAPI(title="memory-service", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.service = service
    app.state.worker = worker
    app.state.worker_running = worker_running
    app.include_router(admin_router)
    app.include_router(runtime_router)

    @app.exception_handler(MemoryError)
    async def memory_error_handler(request: Request, exc: MemoryError):
        status = {"unauthorized": 401, "forbidden": 403, "not_found": 404, "invalid_request": 400}.get(
            exc.code, 500
        )
        return JSONResponse(
            status_code=status,
            content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
        )

    @app.get("/healthz")
    def healthz() -> dict:
        with db.read() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "service": "memory-service"}

    # FastMCP's streamable HTTP app owns the `/mcp` route internally. Mounting
    # it at `/mcp` would expose `/mcp/mcp`; mount it at the root last so the
    # client sees the expected `/mcp` path without a redirect.
    app.mount(
        "/",
        BearerTokenMiddleware(mcp_server.streamable_http_app(), settings.runtime_token),
    )

    return app
