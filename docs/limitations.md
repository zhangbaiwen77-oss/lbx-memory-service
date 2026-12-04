# 已知限制

1. OpenClaw 本地试点已接入 memory-bridge；不同 OpenClaw 版本的 Hook 行为仍需回归验证，适配器契约由 Harness 验证。
2. 提取默认调用配置的 OpenAI 兼容网关；事件文本可能离开本机。提交与处理前对**整个序列化
   payload**（含非 `text` 字段）及候选正文/证据做敏感预筛，命中硬拒绝模式不外发。
3. 中文检索为文本基线（规范化匹配 + FTS5 trigram 短路 + LIKE/bigram 回退）；同义改写可能漏召回，
   是否引入 Embedding 由评估决定（评估同时报告 exact 与 paraphrase recall@8，paraphrase 为决策信号）。
4. SQLite 单写者，适合单用户本地试点；多用户/高并发需评估 PostgreSQL。
5. 无管理 UI，仅 CLI/REST/MCP。
6. 组织知识仅支持 fact/rule/resource，且只能由 admin 手动导入；自动提取永不写入 org
   （user scope 的 preference/fact 允许来自任一蒸馏事件，以支持隐式偏好阈值，仍受 hard_allowed、
   敏感与阈值约束）。
7. Markdown 知识包仅支持简单 YAML front matter + 正文。
8. MCP HTTP transport 需要 Bearer token（与 runtime token 比较，常量时间）；stdio transport
   不鉴权，依赖本地同用户进程边界——不要把 stdio 暴露给其他用户/主机。
9. `experience` 来自 `tool_verified` 事件时必须 `evidence_status=verified`；对话中总结出的经验
   允许以 `user_stated` 写入，默认是 `candidate`，开启 `MEMORY_CONVERSATIONAL_EXPERIENCE_ACTIVE`
   后才直接 `active`。计划/推测保持 `planned/proposed`，不会被写成已执行经验。

## 依赖许可证（交付前核查）

| 依赖 | 许可证 |
|---|---|
| fastapi | MIT |
| uvicorn | BSD-3-Clause |
| pydantic / pydantic-settings | MIT |
| httpx | BSD-3-Clause |
| mcp (Python SDK) | MIT |
| typer | MIT |
| PyYAML | MIT |
| pytest / pytest-cov | MIT |
| ruff | MIT |
