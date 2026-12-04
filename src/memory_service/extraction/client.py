import json
import time
from typing import Protocol

import httpx


class LLMTransientError(Exception):
    pass


class LLMPermanentError(Exception):
    pass


class LLMClient(Protocol):
    def complete_json(self, system: str, user: str) -> dict: ...


class OpenAICompatibleClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.max_retries = max_retries
        self._client = http_client or httpx.Client(timeout=timeout_seconds)

    def complete_json(self, system: str, user: str) -> dict:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        last_error = "unknown"
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
            except httpx.HTTPError as exc:
                last_error = str(exc)
            else:
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = f"http {response.status_code}"
                elif response.status_code >= 400:
                    raise LLMPermanentError(f"http {response.status_code}: {response.text[:300]}")
                else:
                    try:
                        content = response.json()["choices"][0]["message"]["content"]
                        return json.loads(content)
                    except (KeyError, IndexError, json.JSONDecodeError) as exc:
                        last_error = f"invalid response: {exc}"
            if attempt < self.max_retries:
                time.sleep(min(2 ** attempt, 5))
        raise LLMTransientError(last_error)


class FakeLLMClient:
    """Test/harness only: reads fixture candidates embedded in the prompt payload."""

    def complete_json(self, system: str, user: str) -> dict:
        payload_text = user.split("PAYLOAD_JSON:\n", 1)[1].split("\nKNOWN_KEYS_JSON:", 1)[0]
        payload = json.loads(payload_text)
        return {"candidates": payload.get("_fixture_candidates", [])}
