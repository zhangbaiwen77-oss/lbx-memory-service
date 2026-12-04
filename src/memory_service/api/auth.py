import hmac

from fastapi import Request

from memory_service.core.errors import MemoryError
from memory_service.service import RequestContext


class Unauthorized(MemoryError):
    code = "unauthorized"


class Principal:
    def __init__(self, role: str, tenant_id: str, user_id: str):
        self.role = role
        self.tenant_id = tenant_id
        self.user_id = user_id


def authenticate(settings, authorization: str | None, role: str) -> Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise Unauthorized("missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    expected = settings.admin_token if role == "admin" else settings.runtime_token
    if not hmac.compare_digest(token, expected):
        # If token matches the other role's token, return 403 Forbidden instead of 401
        other = settings.runtime_token if role == "admin" else settings.admin_token
        if hmac.compare_digest(token, other):
            from memory_service.service import Forbidden
            raise Forbidden("token not valid for this role")
        raise Unauthorized("invalid token")
    return Principal(role=role, tenant_id=settings.tenant_id, user_id=settings.user_id)


def principal_from_request(request: Request, role: str) -> Principal:
    return authenticate(
        request.app.state.settings,
        request.headers.get("Authorization"),
        role,
    )


def context_from_body(principal: Principal, ctx_in) -> RequestContext:
    if ctx_in is None:
        return RequestContext(tenant_id=principal.tenant_id, user_id=principal.user_id, role=principal.role)
    if principal.role == "runtime" and ctx_in.user_id and ctx_in.user_id != principal.user_id:
        raise Unauthorized("user mismatch")
    return RequestContext(
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        project_id=ctx_in.project_id,
        workspace_id=ctx_in.workspace_id,
        application_id=ctx_in.application_id,
        agent_id=ctx_in.agent_id,
        model_id=ctx_in.model_id,
        request_id=ctx_in.request_id,
        role=principal.role,
    )
