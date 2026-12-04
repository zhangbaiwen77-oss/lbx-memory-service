import json

from typer.testing import CliRunner

from memory_service.cli.admin import app as admin_app


def test_import_package(tmp_path, monkeypatch):
    package = {
        "name": "demo",
        "version": "1.0",
        "entries": [
            {
                "memory_type": "rule",
                "identity": {"rule_key": "sql_dialect"},
                "content": "即席查询使用 Spark SQL",
                "sensitivity": "internal",
                "publication_status": "draft",
            }
        ],
    }
    package_path = tmp_path / "package.json"
    package_path.write_text(json.dumps(package, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "m.db"))
    monkeypatch.setenv("MEMORY_RUNTIME_TOKEN", "rt")
    monkeypatch.setenv("MEMORY_ADMIN_TOKEN", "at")
    result = CliRunner().invoke(admin_app, ["knowledge", "import", str(package_path)])
    assert result.exit_code == 0, result.output
    assert "imported" in result.output


def test_policy_set_rejects_unknown_params(tmp_path, monkeypatch):
    """I9: the CLI must refuse params the policy matrix cannot parse."""
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "m.db"))
    monkeypatch.setenv("MEMORY_RUNTIME_TOKEN", "rt")
    monkeypatch.setenv("MEMORY_ADMIN_TOKEN", "at")
    result = CliRunner().invoke(admin_app, [
        "policy", "set",
        "--scope-type", "project",
        "--memory-type", "rule",
        "--params", '{"confidence_threshold": 0.8, "bogus_key": 1}',
    ])
    assert result.exit_code != 0
    assert "unknown policy params" in result.output

    good = CliRunner().invoke(admin_app, [
        "policy", "set",
        "--scope-type", "project",
        "--memory-type", "rule",
        "--params", '{"confidence_threshold": 0.8}',
    ])
    assert good.exit_code == 0, good.output
