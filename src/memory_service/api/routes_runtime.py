from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response

from memory_service.api import auth, schemas
from memory_service.core.enums import EventType, SensitivityLevel
from memory_service.service import InvalidRequest

router = APIRouter(prefix="/api/v1", tags=["runtime"])


def runtime_principal(request: Request):
    return auth.principal_from_request(request, "runtime")


class RetrieveIn(schemas.ContextIn):
    query: str
    scopes: list[str] = ["user", "project"]
    top_k: int = 8
    include_conflicts: bool = False


class KnowledgeSearchIn(schemas.ContextIn):
    query: str
    top_k: int = 8


class ProposeIn(schemas.ContextIn):
    event_type: str
    source_event_id: str
    payload: dict
    occurred_at: datetime | None = None


class PatchMemoryIn(schemas.ContextIn):
    content: str
    sensitivity: SensitivityLevel | None = None


class CheckpointIn(schemas.ContextIn):
    task_id: str
    goal: str
    completed_steps: list[str] = []
    todo_blockers: list[str] = []
    key_state: dict = {}
    ttl_hours: int | None = None


@router.post("/memories:retrieve")
def retrieve(body: RetrieveIn, request: Request, principal=Depends(runtime_principal)):
    service = request.app.state.service
    settings = request.app.state.settings
    if not 1 <= body.top_k <= settings.recall_max_top_k:
        raise InvalidRequest(f"top_k must be between 1 and {settings.recall_max_top_k}")
    ctx = auth.context_from_body(principal, body)
    return service.retrieve(ctx, body.query, body.scopes, body.top_k, body.include_conflicts)


@router.post("/knowledge:search")
def knowledge_search(body: KnowledgeSearchIn, request: Request, principal=Depends(runtime_principal)):
    service = request.app.state.service
    settings = request.app.state.settings
    if not 1 <= body.top_k <= settings.recall_max_top_k:
        raise InvalidRequest(f"top_k must be between 1 and {settings.recall_max_top_k}")
    ctx = auth.context_from_body(principal, body)
    return service.search_knowledge(ctx, body.query, body.top_k)


@router.post("/memories:propose")
def propose_event(body: ProposeIn, request: Request, response: Response,
                  principal=Depends(runtime_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, body)
    result = service.propose(ctx, body.event_type, body.source_event_id, body.payload, body.occurred_at)
    # Distill events stay 202 (async); a session checkpoint is written
    # synchronously, matching the dedicated POST /checkpoints endpoint (201).
    if body.event_type == EventType.SESSION_CHECKPOINT:
        response.status_code = 201
    else:
        response.status_code = 202
    return result


@router.get("/memories")
def list_memories(request: Request, scope_type: str | None = None, limit: int = 100,
                  principal=Depends(runtime_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.list_memories(ctx, scope_type=scope_type, limit=limit)


@router.get("/memories/{memory_id}")
def get_memory(memory_id: str, request: Request, principal=Depends(runtime_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.get_memory(ctx, memory_id)


@router.patch("/me/memories/{memory_id}")
def patch_memory(memory_id: str, body: PatchMemoryIn, request: Request,
                 principal=Depends(runtime_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, body)
    return service.patch_my_memory(ctx, memory_id, body.content, body.sensitivity)


@router.delete("/me/memories/{memory_id}")
def delete_memory(memory_id: str, request: Request, principal=Depends(runtime_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.delete_my_memory(ctx, memory_id)


@router.post("/checkpoints", status_code=201)
def save_checkpoint(body: CheckpointIn, request: Request, principal=Depends(runtime_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, body)
    return service.save_checkpoint(
        ctx, body.task_id, body.goal, body.completed_steps, body.todo_blockers,
        body.key_state, body.ttl_hours,
    )


@router.get("/checkpoints/{task_id}")
def get_checkpoint(task_id: str, request: Request, principal=Depends(runtime_principal)):
    service = request.app.state.service
    ctx = auth.context_from_body(principal, None)
    return service.get_checkpoint(ctx, task_id)
