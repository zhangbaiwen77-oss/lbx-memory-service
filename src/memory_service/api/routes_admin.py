from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from memory_service.api import auth, schemas
from memory_service.policies.matrix import validate_policy_params
from memory_service.service import InvalidRequest
from memory_service.storage import admin_repo

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


def admin_principal(request: Request):
    return auth.principal_from_request(request, "admin")


class PolicyIn(BaseModel):
    scope_type: str
    memory_type: str
    params: dict
    comment: str | None = None


@router.post("/knowledge:upsert")
def upsert_knowledge(body: schemas.KnowledgeUpsertIn, request: Request, principal=Depends(admin_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    scope_id = body.scope_id or request.app.state.settings.org_domain
    return service.upsert_knowledge(ctx, scope_id, [entry.model_dump(mode="json") for entry in body.entries])


@router.post("/knowledge:import")
def import_knowledge(body: schemas.KnowledgePackageIn, request: Request, principal=Depends(admin_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.import_package(ctx, body.model_dump(mode="json"))


@router.post("/knowledge/{memory_id}:publish")
def publish_knowledge(memory_id: str, request: Request, principal=Depends(admin_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.publish_knowledge(ctx, memory_id)


@router.post("/knowledge/{memory_id}:revoke")
def revoke_knowledge(memory_id: str, request: Request, principal=Depends(admin_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.revoke_knowledge(ctx, memory_id)


@router.delete("/memories/{memory_id}")
def admin_delete(memory_id: str, request: Request, principal=Depends(admin_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.admin_delete(ctx, memory_id)


@router.post("/policies")
def create_policy(body: PolicyIn, request: Request, principal=Depends(admin_principal)):
    try:
        params = validate_policy_params(body.params)
    except ValueError as exc:
        raise InvalidRequest(str(exc))
    with request.app.state.db.write() as conn:
        policy_id = admin_repo.insert_policy_version(
            conn, request.app.state.settings.tenant_id, body.scope_type, body.memory_type,
            params, principal.user_id, body.comment,
        )
    return {"policy_id": policy_id}


@router.get("/policies/{scope_type}/{memory_type}")
def get_policy(scope_type: str, memory_type: str, request: Request, principal=Depends(admin_principal)):
    with request.app.state.db.read() as conn:
        row = admin_repo.get_active_policy(
            conn, request.app.state.settings.tenant_id, scope_type, memory_type
        )
    return {"policy": dict(row) if row else None}


@router.post("/policies/{policy_id}:rollback")
def rollback_policy(policy_id: str, request: Request, principal=Depends(admin_principal)):
    with request.app.state.db.write() as conn:
        admin_repo.rollback_policy(conn, policy_id)
    return {"policy_id": policy_id, "rolled_back": True}


@router.get("/events")
def list_events(request: Request, status: str | None = None, principal=Depends(admin_principal)):
    ctx = auth.context_from_body(principal, None)
    return request.app.state.service.list_events(ctx, status=status)


@router.get("/stats")
def stats(request: Request, principal=Depends(admin_principal)):
    ctx = auth.context_from_body(principal, None)
    return request.app.state.service.stats(ctx)


@router.get("/audit")
def audit(request: Request, limit: int = 100, principal=Depends(admin_principal)):
    ctx = auth.context_from_body(principal, None)
    return request.app.state.service.list_audit(ctx, limit=limit)
