import json
import statistics
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from memory_service.config import Settings
from memory_service.service import MemoryService, RequestContext
from memory_service.storage import admin_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations

DATASET = Path(__file__).with_name("dataset.json")
DISTRACTOR_COUNT = 50

# Synthetic noise entries generated in code (never committed as real data) so
# that recall@k is measured against a non-trivial candidate pool. Fillers are
# worded to avoid the query vocabulary of the curated entries above.
_DISTRACTOR_SUBJECTS = ["会议室", "固定资产", "办公用品", "快递收发", "值班安排", "门禁卡", "停车证"]
_DISTRACTOR_ACTIONS = ["登记", "借用", "归还", "巡检", "报备", "领用"]


def distractor_entries(count: int = DISTRACTOR_COUNT) -> list[dict]:
    entries = []
    for index in range(count):
        subject = _DISTRACTOR_SUBJECTS[index % len(_DISTRACTOR_SUBJECTS)]
        action = _DISTRACTOR_ACTIONS[(index // len(_DISTRACTOR_SUBJECTS)) % len(_DISTRACTOR_ACTIONS)]
        entries.append({
            "memory_type": "fact",
            "identity": {"entity": "行政备查", "attribute": f"item_{index:03d}"},
            # Wording is deliberately disjoint from the curated query
            # vocabulary so noise entries cannot tie with real targets.
            "content": f"行政备查条目{index:03d}：{subject}{action}事项内部留档参考。",
            "sensitivity": "internal",
            "publication_status": "published",
        })
    return entries


def _recall(service, ctx, queries, ids, top_k=8):
    hits = 0
    latencies = []
    for query in queries:
        start = time.perf_counter()
        result = service.search_knowledge(ctx, query["query"], top_k)
        latencies.append((time.perf_counter() - start) * 1000)
        returned = {item["memory_id"] for item in result["items"]}
        expected = {ids[index] for index in query["expected"]}
        hits += 1 if expected & returned else 0
    recall = round(hits / len(queries), 4) if queries else 0.0
    return recall, latencies


def compute() -> dict:
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(
            _env_file=None,
            db_path=Path(tmp) / "eval.db",
            runtime_token="rt",
            admin_token="at",
            llm_mode="fake",
        )
        db = Database(settings.db_path)
        apply_migrations(db)
        with db.write() as conn:
            admin_repo.seed_acl(
                conn,
                settings.tenant_id,
                settings.user_id,
                settings.project_id_list,
                settings.org_domain,
            )
        service = MemoryService(db, settings)
        admin_ctx = RequestContext(
            tenant_id=settings.tenant_id, user_id=settings.user_id, role="admin"
        )
        entries = []
        for entry in dataset["entries"]:
            entries.append({
                "memory_type": entry["memory_type"],
                "identity": entry["identity"],
                "content": entry["content"],
                "sensitivity": "internal",
                "publication_status": "published",
            })
        entries.extend(distractor_entries())
        created = service.upsert_knowledge(admin_ctx, settings.org_domain, entries)["memories"]
        ids = [item["memory_id"] for item in created]
        runtime_ctx = RequestContext(
            tenant_id=settings.tenant_id, user_id=settings.user_id, role="runtime"
        )
        recall_exact, latencies_exact = _recall(service, runtime_ctx, dataset["queries"]["exact"], ids)
        recall_paraphrase, latencies_para = _recall(
            service, runtime_ctx, dataset["queries"]["paraphrase"], ids
        )
        latencies = latencies_exact + latencies_para
        db.close()
    return {
        "pool_size": len(ids),
        "queries": len(dataset["queries"]["exact"]) + len(dataset["queries"]["paraphrase"]),
        "exact_queries": len(dataset["queries"]["exact"]),
        "paraphrase_queries": len(dataset["queries"]["paraphrase"]),
        "recall_at_8_exact": recall_exact,
        "recall_at_8_paraphrase": recall_paraphrase,
        "p95_latency_ms": round(statistics.quantiles(latencies, n=20)[18], 2)
        if len(latencies) >= 20
        else round(max(latencies), 2),
    }


def main() -> None:
    result = compute()
    report = f"""# 文本检索基线评估

生成时间：{datetime.now(timezone.utc).isoformat()}

| 指标 | 结果 |
|---|---|
| 候选池规模（含合成噪声） | {result['pool_size']} |
| exact 查询数 / recall@8 | {result['exact_queries']} / {result['recall_at_8_exact']} |
| paraphrase 查询数 / recall@8 | {result['paraphrase_queries']} / {result['recall_at_8_paraphrase']} |
| P95 延迟（ms） | {result['p95_latency_ms']} |

## 结论

Phase 0 使用规范化文本匹配 + FTS5 trigram 短路 + LIKE/bigram 回退。
- **exact**（查询与目标内容存在词面重叠）recall@8 = {result['recall_at_8_exact']}，验收阈值 0.7。
- **paraphrase**（同义改写，不逐字出现在目标内容中）recall@8 = {result['recall_at_8_paraphrase']}，仅报告不设阈值。

paraphrase recall@8 是未来是否引入本地 Embedding 的**决策信号**：若真实 OpenClaw 场景的
同义改写 recall@8 持续低于 0.7，应评估引入本地 Embedding 作为可重建派生索引；
Phase 0 不实现向量检索。

## 限制

- 评估集为合成数据（{result['pool_size']} 条中含 {DISTRACTOR_COUNT} 条代码生成的噪声条目），不代表真实业务分布。
- paraphrase 查询虽避免逐字子串，仍与目标内容共享部分词面；真实的语义改写召回会低于本结果。
- 延迟为单机 SQLite 环境测量，不包含模型调用。
- 本次未启用向量检索。
"""
    Path("docs/evaluation.md").write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
