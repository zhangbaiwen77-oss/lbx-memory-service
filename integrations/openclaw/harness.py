import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

from integrations.openclaw.adapter import AdapterConfig, MemoryClient

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_health(base_url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(f"{base_url}/healthz", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError("service did not become healthy")


def event_items(base_url: str, admin_token: str) -> list[dict]:
    response = httpx.get(
        f"{base_url}/api/v1/admin/events",
        headers={"Authorization": f"Bearer {admin_token}"},
        timeout=5,
    )
    response.raise_for_status()
    return response.json()["items"]


def wait_event(base_url: str, admin_token: str, source_event_id: str, timeout: float = 10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for event in event_items(base_url, admin_token):
            if event["source_event_id"] == source_event_id and event["status"] in {
                "succeeded", "rejected", "failed"
            }:
                return event
        time.sleep(0.2)
    raise RuntimeError(f"event timeout: {source_event_id}")


def preferred(content="回答先给结论", quote="以后回答先给结论") -> dict:
    return {
        "memory_type": "preference", "scope_type": "user",
        "identity": {"preference_key": "response_style"},
        "content": content, "confidence": 0.95, "evidence_status": "user_stated",
        "evidence_quote": quote, "sensitivity": "internal",
    }


def project_rule() -> dict:
    return {
        "memory_type": "rule", "scope_type": "project",
        "identity": {"rule_key": "storage"},
        "content": "项目 A 使用 SQLite", "confidence": 0.95,
        "evidence_status": "user_stated", "evidence_quote": "项目 A 使用 SQLite",
        "sensitivity": "internal",
    }


def run_scenario(base_url: str, runtime_token: str, admin_token: str) -> list[tuple[str, bool]]:
    common = dict(
        service_url=base_url,
        runtime_token=runtime_token,
        user_id="local-user",
        default_project_id="proj-a",
        application_id="openclaw",
        model_id="deepseek-v4.1-flash",
    )
    agent_a = MemoryClient(AdapterConfig(agent_id="agent-a", **common))
    agent_b = MemoryClient(AdapterConfig(agent_id="agent-b", **common))
    results: list[tuple[str, bool]] = []

    agent_a.propose(
        "explicit_remember", "harness-pref-1",
        {"text": "以后回答先给结论", "_fixture_candidates": [preferred()]},
    )
    wait_event(base_url, admin_token, "harness-pref-1")
    items = agent_b.recall("回答风格", project_id="proj-a", scopes=["user"])
    results.append(("preference shared across agents", any(i["content"] == "回答先给结论" for i in items)))
    preference_id = items[0]["memory_id"] if items else None

    agent_a.propose(
        "phase_completed", "harness-rule-1",
        {"text": "项目 A 使用 SQLite", "_fixture_candidates": [project_rule()]},
        project_id="proj-a",
    )
    wait_event(base_url, admin_token, "harness-rule-1")
    in_a = agent_b.recall("SQLite", project_id="proj-a", scopes=["project"])
    in_b = agent_b.recall("SQLite", project_id="proj-b", scopes=["project"])
    results.append(("project rule visible in project A", any("SQLite" in i["content"] for i in in_a)))
    results.append(("project rule hidden in project B", not in_b))

    duplicate = agent_a.propose(
        "phase_completed", "harness-rule-1",
        {"text": "项目 A 使用 SQLite", "_fixture_candidates": [project_rule()]},
        project_id="proj-a",
    )
    results.append(("duplicate source_event_id is idempotent", bool(duplicate and duplicate.get("duplicate"))))

    if preference_id:
        response = httpx.delete(
            f"{base_url}/api/v1/me/memories/{preference_id}",
            headers={"Authorization": f"Bearer {runtime_token}"},
            timeout=5,
        )
        deleted = response.status_code == 200
        after_delete = agent_b.recall("回答风格", project_id="proj-a", scopes=["user"])
        results.append(("deleted memory is not recalled", deleted and not after_delete))

        agent_a.propose(
            "correction", "harness-pref-replay",
            {"text": "以后回答先给结论", "_fixture_candidates": [preferred()]},
            project_id="proj-a",
        )
        wait_event(base_url, admin_token, "harness-pref-replay")
        replayed = agent_b.recall("回答风格", project_id="proj-a", scopes=["user"])
        results.append(("tombstone blocks auto re-extraction", not replayed))
    else:
        results.append(("deleted memory is not recalled", False))
        results.append(("tombstone blocks auto re-extraction", False))

    checkpoint = agent_a.save_checkpoint(
        "harness-task", "完成记忆服务验证", ["设计"], ["实现"], {"phase": "build"}
    )
    recalled = agent_b.recall("完成记忆服务验证", project_id="proj-a", scopes=["user", "project"])
    results.append(("checkpoint saved", bool(checkpoint and checkpoint.get("checkpoint_id"))))
    results.append(("checkpoint not in long-term recall", all(i.get("memory_type") != "checkpoint" for i in recalled)))

    agent_a.close()
    agent_b.close()
    return results


def main() -> int:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    runtime_token = "harness-runtime"
    admin_token = "harness-admin"
    with tempfile.TemporaryDirectory() as tmp:
        env = os.environ.copy()
        env.update({
            "MEMORY_DB_PATH": str(Path(tmp) / "memory.db"),
            "MEMORY_RUNTIME_TOKEN": runtime_token,
            "MEMORY_ADMIN_TOKEN": admin_token,
            "MEMORY_USER_ID": "local-user",
            "MEMORY_PROJECT_IDS": "proj-a,proj-b",
            "MEMORY_ORG_DOMAIN": "local-org",
            "MEMORY_LLM_MODE": "fake",
            "PYTHONPATH": str(ROOT / "src"),
        })
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "memory_service.api.app:create_app",
             "--factory", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        results: list[tuple[str, bool]] = []
        try:
            wait_health(base_url)
            results.extend(run_scenario(base_url, runtime_token, admin_token))
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        down_client = MemoryClient(
            AdapterConfig(
                service_url=base_url,
                runtime_token=runtime_token,
                user_id="local-user",
                default_project_id="proj-a",
            )
        )
        results.append(("service down degrades to empty recall", down_client.recall("任意查询") == []))
        down_client.close()
    for name, passed in results:
        print(("PASS" if passed else "FAIL"), name)
    return 0 if all(passed for _, passed in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
