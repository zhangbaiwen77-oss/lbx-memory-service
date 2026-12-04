from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MEMORY_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    db_path: Path = Path("data/memory.db")
    host: str = "127.0.0.1"
    port: int = 8737
    tenant_id: str = "local"
    user_id: str = "local-user"
    project_ids: str = "local-project"
    org_domain: str = "local-org"
    runtime_token: str = ""
    admin_token: str = ""

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "deepseek-v4.1-flash"
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_mode: str = "real"

    worker_poll_seconds: float = 1.0
    worker_lease_seconds: int = 300
    worker_max_attempts: int = 3
    cleanup_interval_seconds: int = 300
    event_retention_days: int = 14
    checkpoint_ttl_hours: int = 24
    preference_support_threshold: int = 3

    # Capture expansion: when enabled, turn_evidence events are queued for
    # distillation instead of being stored as evidence only. This is what lets
    # ordinary (non-trigger-word) OpenClaw turns become long-term memories.
    distill_turn_evidence: bool = False
    # Conversation-derived experience (no tool verification) is written as a
    # candidate by default. Set true only if the operator accepts the lower
    # evidence bar and wants it recallable immediately.
    conversational_experience_active: bool = False
    # How many existing memories are shown to the extractor so it can reuse
    # stable identity keys across sessions (dedup / revocation).
    known_keys_limit: int = 30

    recall_top_k: int = 8
    recall_max_top_k: int = 50
    recall_token_budget: int = 1200

    max_payload_bytes: int = 262144
    max_content_chars: int = 8000
    log_level: str = "INFO"

    @property
    def project_id_list(self) -> list[str]:
        return [item.strip() for item in self.project_ids.split(",") if item.strip()]

    @property
    def llm_configured(self) -> bool:
        """Whether an extraction model is usable.

        `fake` mode always works (test/harness fixture client); real mode
        requires base_url, api_key and model to be set.
        """
        if self.llm_mode == "fake":
            return True
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @model_validator(mode="after")
    def _validate_tokens(self) -> "Settings":
        if not self.runtime_token:
            raise ValueError("MEMORY_RUNTIME_TOKEN is required")
        if not self.admin_token:
            raise ValueError("MEMORY_ADMIN_TOKEN is required")
        if self.runtime_token == self.admin_token:
            raise ValueError("runtime and admin tokens must differ")
        return self
