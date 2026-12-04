# 架构概览

Memory Service 采用单进程架构，核心组件：

## 存储层

- **SQLite 主库**：权威数据源，支持 user/project/org 三类作用域
- **FTS5 全文索引**：与业务写入同事务维护；检索时作为候选短路过滤器（见下）
- **事件队列**：异步提取管道，支持重试与死信；事件 payload 带 `expires_at`，由 worker 定期清理

## 服务层

- **MemoryService**：核心业务逻辑，封装 upsert/search/lifecycle
- **RequestContext**：携带 tenant/user/role 的可信上下文
- **ExtractionWorker**：后台轮询 pending 事件，调用 LLM 提取记忆；
  未配置 LLM（`MEMORY_LLM_*`）时 worker 不启动，蒸馏事件保持 pending（不消耗 attempts），
  手动导入、检索、删除、检查点仍可用

## 检索路径（spec §11.2）

1. 先做租户/ACL/scope/status 过滤（`list_recallable`），权限过滤永远先于文本匹配。
2. 若 compact query ≥ 3 字且 FTS 可用：用 FTS5 `MATCH`（trigram + bm25）命中 memory_id
   作为候选短路（shortlist）；FTS 仅用于过滤，不参与打分。
3. FTS 不可用或无命中：回退为对全部可召回行做 bigram/LIKE 打分。
4. 统一由 `retrieval/engine.py` 排序，再按 top-k + token 预算截断（`truncated` 标记）。

## 接口层

- **REST API**：FastAPI 实现，Bearer token 鉴权
- **MCP Server**：stdio/http 双传输。HTTP transport 挂载在 `/mcp`，经 Bearer token
  中间件鉴权（`hmac.compare_digest` 常量时间比较，失败返回 401 JSON）；
  stdio 保持不鉴权——它运行在本地同用户进程边界内
- **OpenClaw Adapter**：薄适配层，契约由 Harness 验证

## 写入路径

1. 事件写入 → pending 状态（提交前对整个 payload 做敏感预筛，含非 text 字段）
2. Worker 抢占 → processing
3. LLM 提取 → 候选准入（作用域/类型归一化、敏感、经验按来源校验、证据子串）→ 合并
4. 成功/失败/拒绝 → 终态；未预期异常有限退避重试，超过上限置 `failed`，不标 rejected

更完整的实现说明（记忆类型、作用域、蒸馏、存储、检索、Agent 调用）见
[openclaw-memory-architecture.html](openclaw-memory-architecture.html)。
