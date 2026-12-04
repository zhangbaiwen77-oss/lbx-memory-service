import logging
import os
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)


@dataclass
class AdapterConfig:
    service_url: str
    runtime_token: str
    user_id: str
    default_project_id: str | None = None
    application_id: str = "openclaw"
    agent_id: str = "openclaw-agent"
    model_id: str = "deepseek-v4.1-flash"
    recall_timeout: float = 2.0
    propose_timeout: float = 5.0

    @classmethod
    def from_env(cls, prefix: str = "OPENCLAW_MEMORY_") -> "AdapterConfig":
        return cls(
            service_url=os.environ.get(prefix + "SERVICE_URL", "http://127.0.0.1:8737"),
            runtime_token=os.environ.get(prefix + "TOKEN", ""),
            user_id=os.environ.get(prefix + "USER_ID", "local-user"),
            default_project_id=os.environ.get(prefix + "PROJECT_ID", "local-project"),
            application_id=os.environ.get(prefix + "APPLICATION_ID", "openclaw"),
            agent_id=os.environ.get(prefix + "AGENT_ID", "openclaw-agent"),
            model_id=os.environ.get(prefix + "MODEL_ID", "deepseek-v4.1-flash"),
        )


class MemoryClient:
    def __init__(self, config: AdapterConfig, http_client: httpx.Client | None = None):
        self.config = config
        self._client = http_client or httpx.Client()

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.config.runtime_token}"}

    def _body(self, project_id: str | None = None) -> dict:
        return {
            "user_id": self.config.user_id,
            "project_id": project_id or self.config.default_project_id,
            "application_id": self.config.application_id,
            "agent_id": self.config.agent_id,
            "model_id": self.config.model_id,
        }

    def recall(self, query: str, project_id: str | None = None,
               scopes: list[str] | None = None, top_k: int = 8) -> list[dict]:
        try:
            response = self._client.post(
                f"{self.config.service_url}/api/v1/memories:retrieve",
                headers=self._headers(),
                json={**self._body(project_id), "query": query,
                      "scopes": scopes or ["user", "project"], "top_k": top_k},
                timeout=self.config.recall_timeout,
            )
            response.raise_for_status()
            return response.json().get("items", [])
        except httpx.HTTPError as exc:
            logger.warning("recall failed, degrading to empty result: %s", exc)
            return []

    def propose(self, event_type: str, source_event_id: str, payload: dict,
                project_id: str | None = None) -> dict | None:
        try:
            response = self._client.post(
                f"{self.config.service_url}/api/v1/memories:propose",
                headers=self._headers(),
                json={**self._body(project_id), "event_type": event_type,
                      "source_event_id": source_event_id, "payload": payload},
                timeout=self.config.propose_timeout,
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            logger.warning("propose failed (event %s): %s", source_event_id, exc)
            return None

    def propose_turn(self, text: str, source_event_id: str, project_id: str | None = None):
        return self.propose("turn_evidence", source_event_id, {"text": text}, project_id)

    def propose_phase_completed(self, summary: str, source_event_id: str,
                                project_id: str | None = None):
        return self.propose("phase_completed", source_event_id,
                            {"text": summary, "phase": "completed"}, project_id)

    def propose_decision(self, decision: str, rationale: str, source_event_id: str,
                         project_id: str | None = None):
        return self.propose("decision", source_event_id,
                            {"text": f"{decision}\n理由：{rationale}"}, project_id)

    def propose_correction(self, correction: str, source_event_id: str,
                           project_id: str | None = None):
        return self.propose("correction", source_event_id, {"text": correction}, project_id)

    def propose_tool_verified(self, result: str, source_event_id: str,
                              project_id: str | None = None):
        return self.propose("tool_verified", source_event_id, {"text": result}, project_id)

    def save_checkpoint(self, task_id: str, goal: str, completed_steps: list[str],
                        todo_blockers: list[str], key_state: dict,
                        project_id: str | None = None) -> dict | None:
        try:
            response = self._client.post(
                f"{self.config.service_url}/api/v1/checkpoints",
                headers=self._headers(),
                json={**self._body(project_id), "task_id": task_id, "goal": goal,
                      "completed_steps": completed_steps, "todo_blockers": todo_blockers,
                      "key_state": key_state},
                timeout=self.config.propose_timeout,
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as exc:
            logger.warning("checkpoint save failed (task %s): %s", task_id, exc)
            return None

    def close(self) -> None:
        self._client.close()
