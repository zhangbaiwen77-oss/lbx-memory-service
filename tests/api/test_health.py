from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings


def test_healthz(tmp_path):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
