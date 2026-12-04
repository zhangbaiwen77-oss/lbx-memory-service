import pytest
from pydantic import ValidationError

from memory_service.config import Settings


def make_settings(tmp_path, **overrides):
    values = dict(
        _env_file=None,
        db_path=tmp_path / "memory.db",
        runtime_token="runtime-token",
        admin_token="admin-token",
    )
    values.update(overrides)
    return Settings(**values)


def test_defaults_and_project_list(tmp_path):
    s = make_settings(tmp_path)
    assert s.tenant_id == "local"
    assert s.user_id == "local-user"
    assert s.org_domain == "local-org"
    assert s.project_id_list == ["local-project"]
    assert s.llm_model == "deepseek-v4.1-flash"
    assert s.recall_top_k == 8


def test_project_list_trims_and_drops_blanks(tmp_path):
    s = make_settings(tmp_path, project_ids=" proj-a, ,proj-b ")
    assert s.project_id_list == ["proj-a", "proj-b"]


def test_tokens_must_be_present_and_different(tmp_path):
    with pytest.raises(ValidationError):
        make_settings(tmp_path, runtime_token="")
    with pytest.raises(ValidationError):
        make_settings(tmp_path, runtime_token="same", admin_token="same")


def test_llm_configured_for_fake_mode(tmp_path):
    assert make_settings(tmp_path, llm_mode="fake").llm_configured is True


def test_llm_configured_requires_full_real_config(tmp_path):
    # Real mode with no gateway: unconfigured.
    assert make_settings(tmp_path, llm_mode="real").llm_configured is False
    assert make_settings(
        tmp_path, llm_mode="real", llm_base_url="http://gateway/v1", llm_api_key=""
    ).llm_configured is False
    assert make_settings(
        tmp_path, llm_mode="real", llm_base_url="http://gateway/v1",
        llm_api_key="key", llm_model="",
    ).llm_configured is False


def test_llm_configured_true_for_complete_real_config(tmp_path):
    assert make_settings(
        tmp_path,
        llm_mode="real",
        llm_base_url="http://gateway/v1",
        llm_api_key="key",
        llm_model="model-x",
    ).llm_configured is True
