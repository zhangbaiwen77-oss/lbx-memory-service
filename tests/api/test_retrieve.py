from fastapi.testclient import TestClient

from memory_service.api.app import create_app
from memory_service.config import Settings


def make_client(tmp_path):
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "m.db",
        runtime_token="rt",
        admin_token="at",
        project_ids="proj-a,proj-b",
    )
    return TestClient(create_app(settings))


def admin_headers():
    return {"Authorization": "Bearer at"}


def runtime_headers():
    return {"Authorization": "Bearer rt"}


def add_org_fact(client, entity="公司", attribute="报销制度", content="公司报销制度以财务部发布为准"):
    response = client.post(
        "/api/v1/admin/knowledge:upsert",
        json={
            "scope_id": "local-org",
            "entries": [{
                "memory_type": "fact",
                "identity": {"entity": entity, "attribute": attribute},
                "content": content,
                "sensitivity": "internal",
                "publication_status": "published",
            }],
        },
        headers=admin_headers(),
    )
    assert response.status_code == 200
    return response.json()["memories"][0]["memory_id"]


def test_knowledge_search_returns_published_org_fact(tmp_path):
    client = make_client(tmp_path)
    with client:
        memory_id = add_org_fact(client)
        response = client.post(
            "/api/v1/knowledge:search",
            json={"query": "报销制度"},
            headers=runtime_headers(),
        )
    assert response.status_code == 200
    assert [item["memory_id"] for item in response.json()["items"]] == [memory_id]


def test_memory_search_does_not_include_org(tmp_path):
    client = make_client(tmp_path)
    with client:
        add_org_fact(client)
        response = client.post(
            "/api/v1/memories:retrieve",
            json={"query": "报销制度", "scopes": ["user", "project"], "project_id": "proj-a"},
            headers=runtime_headers(),
        )
    assert response.status_code == 200
    assert response.json()["items"] == []


def add_org_fact_raw(client, entity, attribute, content):
    response = client.post(
        "/api/v1/admin/knowledge:upsert",
        json={
            "scope_id": "local-org",
            "entries": [{
                "memory_type": "fact",
                "identity": {"entity": entity, "attribute": attribute},
                "content": content,
                "sensitivity": "internal",
                "publication_status": "published",
            }],
        },
        headers=admin_headers(),
    )
    assert response.status_code == 200
    return response.json()["memories"][0]["memory_id"]


def test_fts_shortlist_narrows_candidates(tmp_path):
    """I6: for a >=3-char query the FTS path shortlists matches; the fallback
    (bigram over all rows) would also return the weaker partial match."""
    client = make_client(tmp_path)
    with client:
        target_id = add_org_fact_raw(client, "公司", "报销制度", "公司报销制度由财务部统一发布")
        partial_id = add_org_fact_raw(client, "公司", "考勤制度", "公司考勤制度按门禁记录确认")
        response = client.post(
            "/api/v1/knowledge:search",
            json={"query": "统一发布"},  # contiguous phrase only in the target
            headers=runtime_headers(),
        )
    assert response.status_code == 200
    assert [item["memory_id"] for item in response.json()["items"]] == [target_id]

    # Prove the FTS index really is the source of the shortlist.
    from memory_service.storage import fts

    with client.app.state.db.read() as conn:
        hits = fts.search(conn, "统一发布", 10)
    assert [memory_id for memory_id, _rank in hits] == [target_id]
    assert partial_id


def test_retrieval_falls_back_when_fts_unavailable(tmp_path):
    """I6: with FTS unavailable, retrieval still works over all recallable rows."""
    client = make_client(tmp_path)
    with client:
        memory_id = add_org_fact_raw(client, "公司", "数据安全", "敏感数据访问需要审批")
        # Simulate a build without FTS5 support: disable and empty the index.
        with client.app.state.db.write() as conn:
            conn.execute("UPDATE schema_meta SET value='none' WHERE key='fts_tokenizer'")
            conn.execute("DELETE FROM memory_fts")
        response = client.post(
            "/api/v1/knowledge:search",
            json={"query": "敏感数据审批"},  # >= 3 chars, would use FTS when enabled
            headers=runtime_headers(),
        )
    assert response.status_code == 200
    assert [item["memory_id"] for item in response.json()["items"]] == [memory_id]


def test_short_query_skips_fts_and_still_recalls(tmp_path):
    """I6: a <3-char compact query uses the bigram fallback path."""
    client = make_client(tmp_path)
    with client:
        memory_id = add_org_fact_raw(client, "公司", "报销制度", "公司报销制度由财务部统一发布")
        response = client.post(
            "/api/v1/knowledge:search",
            json={"query": "报销"},
            headers=runtime_headers(),
        )
    assert response.status_code == 200
    assert [item["memory_id"] for item in response.json()["items"]] == [memory_id]
