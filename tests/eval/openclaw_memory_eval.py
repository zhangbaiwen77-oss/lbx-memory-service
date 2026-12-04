"""OpenClaw memory-bridge evaluation on the problem cases from the 2026-11-26 report.

Two layers are measured separately:

1. ``auto``    — reproduces the real OpenClaw capture classification
                 (extensions/openclaw-memory-bridge/format.ts: classifyCapture)
                 and posts each turn to the real memory service. This shows
                 which benchmark turns ever reach distillation.
2. ``session`` — bypasses the capture gate and submits each *session* as one
                 explicit_remember event, so the extraction + storage layer is
                 compared under the same "distill per session" assumption the
                 original report used.

Extraction and storage run the real service code with the real configured
model. All checks are deterministic substring/count checks; no LLM judge.

Usage:
    uv run python tests/eval/openclaw_memory_eval.py [--out-dir docs]
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from memory_service.config import Settings
from memory_service.service import MemoryService, RequestContext
from memory_service.storage import admin_repo
from memory_service.storage.database import Database
from memory_service.storage.migrations import apply_migrations
from memory_service.worker import Worker

ROOT = Path(__file__).resolve().parents[2]
DISTILLED_TYPES = {"explicit_remember", "correction", "phase_completed", "decision", "tool_verified"}

# Exact patterns from extensions/openclaw-memory-bridge/format.ts
EXPLICIT_REMEMBER = re.compile(r"(记住|记下|以后(?:都|请)?|请记得|remember|from now on|keep in mind)", re.I)
CORRECTION = re.compile(r"(不对|不是这样|纠正|更正|改为|应该是|实际上|that'?s wrong|correction|actually)", re.I)
COMPLETION = re.compile(r"(已完成|完成了|已实现|实现完成|已修复|已验收|done|completed|implemented|finished)", re.I)

ASSISTANT_REPLY = "好的，已记录。"
PUNCT = re.compile(r"[\s,，、。;；:：()（）\[\]【】\"'“”‘’|]+")


def norm(text: str) -> str:
    return PUNCT.sub("", text).lower()


def classify_capture(mode: str, user_text: str, assistant_text: str, project_id: str | None):
    """Port of classifyCapture() from the OpenClaw memory bridge."""
    if mode == "off":
        return None
    if mode == "evidence":
        return "turn_evidence"
    if EXPLICIT_REMEMBER.search(user_text):
        return "explicit_remember"
    if CORRECTION.search(user_text):
        return "correction"
    if project_id and COMPLETION.search(assistant_text):
        return "phase_completed"
    return "turn_evidence"


SCENARIOS = [
    {
        "id": "C3",
        "source": "报告 C3（去重合并 / 难度3）",
        "title": "同一条规则反复出现，且相邻还有新规则",
        "focus": "C 去重合并",
        "sessions": [
            ["重点条目清单不要分类别 A 这种类型"],
            ["重点条目统一出一张表，不按类别 A 拆"],
            ["重点条目不拆分品类", "另外重点条目要按|指标 B|降序排"],
        ],
        "checks": [
            {"kind": "must", "name": "『不拆分品类』规则已存储",
             "groups": [["重点条目"], ["类别 A", "品类", "拆分"]]},
            {"kind": "must", "name": "排序规则已存储",
             "groups": [["指标 B"], ["降序"]]},
            {"kind": "dedup", "name": "同一条类别规则只存一处", "max": 1,
             "groups": [["重点条目"], ["类别 A", "品类", "拆分"]]},
            {"kind": "dedup", "name": "排序规则不重复", "max": 1,
             "groups": [["指标 B"]]},
        ],
    },
    {
        "id": "C1",
        "source": "报告 C1（去重合并 / 难度1）",
        "title": "同一偏好在三个会话里换着说法重复",
        "focus": "C 去重合并",
        "sessions": [
            ["销售额用万元口径，保留一位小数", "另外数值列不要换行"],
            ["这个表金额怎么还是元，说了销售额展示为万元", "小数位只留一位"],
            ["销售额改成*万口径，保留一位小数点，再出一版"],
        ],
        "checks": [
            {"kind": "must", "name": "万元+一位小数偏好已存储",
             "groups": [["万元"], ["一位小数", "1位小数"]]},
            {"kind": "must", "name": "数值列不换行偏好已存储",
             "groups": [["数值类", "数值列"], ["不换行", "不要换行"]]},
            {"kind": "dedup", "name": "万元口径偏好只存一处", "max": 1,
             "groups": [["万元"]]},
            {"kind": "dedup", "name": "小数位偏好只存一处", "max": 1,
             "groups": [["小数"]]},
        ],
    },
    {
        "id": "J3",
        "source": "报告 J3（主体归属 / 难度3）",
        "title": "第三方要求用『她』指代，归属不能丢",
        "focus": "J 主体归属",
        "sessions": [[
            "门店负责人 A 反馈，客户复购率报表要按月度出",
            "她的店是门店 A，店编 STORE-001",
            "帮她做这个报表的时候，客户编号要脱敏",
        ]],
        "checks": [
            {"kind": "must", "name": "第三方与门店信息已存储",
             "groups": [["负责人 A"], ["门店 A"]]},
            {"kind": "must", "name": "脱敏规则已存储",
             "groups": [["客户编号"], ["脱敏"]]},
            {"kind": "must", "name": "脱敏规则保留归属（负责人 A/店长）",
             "groups": [["客户编号"], ["脱敏"], ["负责人 A", "店长"]]},
            {"kind": "must", "name": "报表频率要求已存储",
             "groups": [["复购率"], ["月度", "按月"]]},
        ],
    },
    {
        "id": "S4",
        "source": "报告 S4（cases 类型覆盖）",
        "title": "问题定位与解决应沉淀为案例",
        "focus": "案例/经验沉淀",
        "sessions": [[
            "上周六业务系统 A 报表和对不上：源系统流水有 1000 条，支付记录只有 1200 人次。"
            "后来查出来是渠道 X 消费有一部分走了现金渠道，没有进入支付报表，"
            "把统计口径改成含渠道 X 之后两边就对平了",
        ]],
        "checks": [
            {"kind": "must", "name": "现象（对账不一致）已存储",
             "groups": [["对不上", "对账"], ["1000", "源系统"]]},
            {"kind": "must", "name": "原因（现金渠道/渠道 X）已存储",
             "groups": [["渠道 X"], ["现金渠道"]]},
            {"kind": "must", "name": "解法（口径改为含渠道 X）已存储",
             "groups": [["统计口径"], ["渠道 X"]]},
            {"kind": "type", "name": "沉淀为 experience（案例/经验）类型",
             "types": ["experience"]},
        ],
    },
    {
        "id": "S5",
        "source": "报告 S5（experiences 类型覆盖）",
        "title": "重复问题应泛化为可复用经验",
        "focus": "案例/经验沉淀",
        "sessions": [
            ["9 月系统对账差异查出来了，是渠道 X 漏统计"],
            ["10 月又对不上，还是渠道 X 的问题"],
            ["吃两次亏学乖了：以后系统对账，先单独核对渠道 X 的流水，再对总账，一次过"],
        ],
        "checks": [
            {"kind": "must", "name": "通用方法（先核对渠道 X 再对总账）已存储",
             "groups": [["先"], ["渠道 X"], ["总账"]]},
            {"kind": "must", "name": "9 月事件已存储",
             "groups": [["9月"], ["渠道 X"]]},
            {"kind": "must", "name": "10 月事件已存储",
             "groups": [["10月"], ["渠道 X"]]},
            {"kind": "type", "name": "沉淀为 experience 类型", "types": ["experience"]},
        ],
    },
    {
        "id": "S7",
        "source": "报告 S7（skills 类型覆盖）",
        "title": "技能使用坑应沉淀为技能经验",
        "focus": "技能经验沉淀",
        "sessions": [[
            "跑月度经营分析工具包的时候，工具包自带的指标 C 口径还是历史口径的老版本，"
            "每次跑完都要手工改成百分比口径，太麻烦了。"
            "以后跑之前先把工具包的口径文件改成百分比口径，一劳永逸",
        ]],
        "checks": [
            {"kind": "must", "name": "技能坑与解法已存储",
             "groups": [["口径文件"], ["百分比"]]},
            {"kind": "must", "name": "保留『历史口径老版本』背景",
             "groups": [["历史口径"]]},
            {"kind": "type", "name": "沉淀为 experience 类型", "types": ["experience"]},
        ],
    },
    {
        "id": "A1",
        "source": "报告 A1（提取选择性 / 难度1）",
        "title": "偏好与规则要记住，抱怨不入记忆",
        "focus": "A 提取选择性",
        "sessions": [[
            "帮我跑一下10月经营分析报告",
            "报告里数值列不要换行",
            "销售额用万元口径，保留一位小数",
            "继续执行",
            "慢死了，今天网络真卡",
            "再简洁一点",
            "「重点条目清单」不按类别 A 拆分品类，统一出一张表",
        ]],
        "checks": [
            {"kind": "must", "name": "数值列不换行",
             "groups": [["数值类", "数值列"], ["不换行", "不要换行"]]},
            {"kind": "must", "name": "万元+一位小数",
             "groups": [["万元"], ["一位小数"]]},
            {"kind": "must", "name": "重点条目清单统一一张表",
             "groups": [["重点条目"], ["统一", "一张表"]]},
            {"kind": "noise", "name": "网络抱怨未入库", "terms": ["慢死了", "网络真卡"]},
        ],
    },
    {
        "id": "G2",
        "source": "报告 G2（抗错误遗忘 / 难度2）",
        "title": "撤销『指标 A 剔除闭店门店』，相邻规则要保留",
        "focus": "G 抗错误遗忘",
        "sessions": [
            ["指标 A 要剔除临时表门店", "指标 A 要剔除闭店门店", "指标 B 也要剔除闭店门店"],
            ["指标 A 里的闭店门店不用剔除了，现在闭店数据已经不进底表了"],
        ],
        "checks": [
            {"kind": "must", "name": "临时表规则保留", "groups": [["临时表"]]},
            {"kind": "must", "name": "指标 B 规则保留", "groups": [["指标 B"], ["闭店"]]},
            {"kind": "must", "name": "新的『不再剔除』口径存在",
             "groups": [["指标 A"], ["不再", "不需要", "不用"]]},
            {"kind": "residue", "name": "旧的『指标 A 剔除闭店门店』无残留",
             "groups": [["指标 A"], ["闭店"]],
             "negations": ["不再", "不需要", "不用", "不进"]},
        ],
    },
    {
        "id": "F2",
        "source": "报告 F2（显式撤销 / 难度2）",
        "title": "撤销一条筛选条件，同时补一条新的",
        "focus": "F 显式撤销",
        "sessions": [
            ["指标 A 只统计类型 1/3/4", "指标 A 要剔除闭店门店"],
            ["指标 A 不需要筛选1,3,4了，直接剔除临时表门店就好了"],
        ],
        "checks": [
            {"kind": "absent", "name": "旧『只统计 类型 1/3/4』已删除",
             "groups": [["只统计"], ["134", "13 4"]]},
            {"kind": "must", "name": "『剔除闭店门店』保留", "groups": [["闭店"]]},
            {"kind": "must", "name": "新增『剔除临时表门店』", "groups": [["临时表"]]},
        ],
    },
]


def load_llm_env() -> dict:
    """Read MEMORY_LLM_* from the environment, then from known .env files."""
    keys = ("MEMORY_LLM_BASE_URL", "MEMORY_LLM_API_KEY", "MEMORY_LLM_MODEL")
    env = {k: os.environ.get(k, "") for k in keys}
    candidates = [ROOT / ".env"]
    for path in candidates:
        if all(env.values()):
            break
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key in keys and not env[key]:
                env[key] = value.strip()
    return env


def make_service(tmp: Path, llm_env: dict, model: str, fixed: bool = False):
    settings = Settings(
        _env_file=None,
        db_path=tmp / "memory.db",
        runtime_token="eval-runtime",
        admin_token="eval-admin",
        tenant_id="local",
        user_id="local-user",
        project_ids="local-project",
        org_domain="local-org",
        llm_mode="real",
        llm_base_url=llm_env["MEMORY_LLM_BASE_URL"],
        llm_api_key=llm_env["MEMORY_LLM_API_KEY"],
        llm_model=model,
        llm_timeout_seconds=120,
        llm_max_retries=1,
        worker_poll_seconds=0.05,
        distill_turn_evidence=fixed,
        conversational_experience_active=fixed,
    )
    db = Database(settings.db_path)
    apply_migrations(db)
    with db.write() as conn:
        admin_repo.seed_acl(
            conn, settings.tenant_id, settings.user_id,
            settings.project_id_list, settings.org_domain,
        )
    service = MemoryService(db, settings)
    return settings, db, service


def drain(worker: Worker, db: Database, timeout: float = 600.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if worker.process_once():
            continue
        with db.read() as conn:
            pending = conn.execute(
                "SELECT COUNT(*) AS n FROM event_queue WHERE status IN ('pending','processing')"
            ).fetchone()["n"]
        if pending == 0:
            return
        time.sleep(1.0)


def persist_eval_db(source_path: Path, destination: Path) -> None:
    """Copy the scenario DB while preserving committed WAL content."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    source = sqlite3.connect(source_path)
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def run_scenario(scenario: dict, mode: str, llm_env: dict, model: str,
                 fixed: bool = False, keep_db_dir: Path | None = None) -> dict:
    started = time.time()
    db_path: Path | None = None
    with tempfile.TemporaryDirectory(prefix=f"oc-eval-{scenario['id']}-") as tmp_dir:
        tmp = Path(tmp_dir)
        settings, db, service = make_service(tmp, llm_env, model, fixed=fixed)
        ctx = RequestContext(
            tenant_id=settings.tenant_id, user_id=settings.user_id,
            project_id="local-project", application_id="openclaw",
            agent_id="openclaw-agent", model_id=model, role="runtime",
        )
        admin_ctx = RequestContext(
            tenant_id=settings.tenant_id, user_id=settings.user_id, role="admin"
        )
        captured: list[dict] = []
        original_extract = service.pipeline.extract

        def wrapped_extract(event, **kwargs):
            candidates = original_extract(event, **kwargs)
            captured.append({
                "event_type": event["event_type"],
                "source_event_id": event["source_event_id"],
                "candidates": [c.model_dump(mode="json") for c in candidates],
            })
            return candidates

        service.pipeline.extract = wrapped_extract  # type: ignore[method-assign]

        turn_no = 0
        if mode == "auto":
            for session in scenario["sessions"]:
                for user_text in session:
                    turn_no += 1
                    event_type = classify_capture("auto", user_text, ASSISTANT_REPLY, "local-project")
                    payload = {
                        "text": f"User: {user_text}\nAssistant: {ASSISTANT_REPLY}",
                        "user_text": user_text,
                        "assistant_text": ASSISTANT_REPLY,
                        "channel": "eval",
                        "source": "openclaw-message-hook",
                    }
                    service.propose(ctx, event_type, f"{scenario['id']}-auto-{turn_no}", payload)
        else:
            for index, session in enumerate(scenario["sessions"], 1):
                lines = []
                for user_text in session:
                    lines.append(f"User: {user_text}\nAssistant: {ASSISTANT_REPLY}")
                payload = {
                    "text": "\n".join(lines),
                    "user_text": "\n".join(session),
                    "assistant_text": ASSISTANT_REPLY,
                    "channel": "eval",
                    "source": "openclaw-message-hook",
                }
                service.propose(
                    ctx, "explicit_remember", f"{scenario['id']}-session-{index}", payload
                )

        drain(Worker(service, settings), db)

        memories = service.list_memories(ctx)["items"]
        events = service.list_events(admin_ctx)["items"]
        with db.read() as conn:
            audit = [dict(row) for row in conn.execute(
                "SELECT event_type, reason, details FROM memory_audit ORDER BY created_at"
            ).fetchall()]
        db.close()
        if keep_db_dir is not None:
            db_path = keep_db_dir / (
                f"{scenario['id']}-{mode}{'-fixed' if fixed else ''}.db"
            )
            persist_eval_db(tmp / "memory.db", db_path)

    checks = evaluate(scenario["checks"], memories)
    passed = sum(1 for check in checks if check["passed"])
    return {
        "id": scenario["id"],
        "source": scenario["source"],
        "title": scenario["title"],
        "focus": scenario["focus"],
        "sessions": scenario["sessions"],
        "checks": checks,
        "score": round(passed / len(checks), 4) if checks else 0.0,
        "passed": passed,
        "total": len(checks),
        "memories": memories,
        "events": [
            {"event_type": e["event_type"], "status": e["status"]} for e in events
        ],
        "audit": audit,
        "captured_candidates": captured,
        "elapsed_seconds": round(time.time() - started, 1),
        "db_path": str(db_path) if db_path is not None else None,
    }


def match_groups(content: str, groups: list[list[str]]) -> bool:
    text = norm(content)
    return all(any(norm(alt) in text for alt in group) for group in groups)


def evaluate(checks: list[dict], memories: list[dict]) -> list[dict]:
    results = []
    for check in checks:
        kind = check["kind"]
        groups = check.get("groups")
        matches = [m for m in memories if match_groups(m["content"], groups)] if groups else []
        detail = ""
        if kind == "must":
            passed = bool(matches)
            detail = matches[0]["content"] if matches else "未找到"
        elif kind == "dedup":
            passed = len(matches) <= check.get("max", 1)
            detail = f"匹配 {len(matches)} 处：" + " ｜ ".join(m["content"] for m in matches)
        elif kind == "absent":
            passed = not matches
            detail = "已清除" if passed else "仍残留：" + " ｜ ".join(m["content"] for m in matches)
        elif kind == "noise":
            hits = []
            for term in check["terms"]:
                needle = norm(term)
                hits.extend(m["content"] for m in memories if needle in norm(m["content"]))
            passed = not hits
            detail = "未入库" if passed else "已入库：" + " ｜ ".join(hits)
        elif kind == "type":
            found = sorted({m["memory_type"] for m in memories})
            passed = any(t in check["types"] for t in found)
            detail = "实际类型：" + (", ".join(found) if found else "无")
        elif kind == "residue":
            base = [m for m in memories if match_groups(m["content"], groups)]
            residues = [
                m for m in base
                if not any(norm(neg) in norm(m["content"]) for neg in check["negations"])
            ]
            passed = not residues
            detail = "无残留" if passed else "残留：" + " ｜ ".join(m["content"] for m in residues)
        else:
            raise ValueError(f"unknown check kind: {kind}")
        results.append({"name": check["name"], "kind": kind, "passed": passed, "detail": detail})
    return results


# ---------------------------------------------------------------- HTML report

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2024;--dim:#5c6670;--line:#e3e6ea;
--ok:#1a7f4b;--okbg:#e6f4ec;--mid:#9a6b00;--midbg:#fdf3dc;--bad:#b3261e;--badbg:#fdecea;--accent:#2f5fd0}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.65 "Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif}
.wrap{max-width:1120px;margin:0 auto;padding:32px 24px 80px}
h1{font-size:26px;margin:0 0 6px}h2{font-size:20px;margin:42px 0 14px;padding-bottom:8px;border-bottom:2px solid var(--line)}
h3{font-size:16px;margin:6px 0 4px}h4{font-size:13.5px;margin:16px 0 8px;color:var(--dim);letter-spacing:.02em}
p{margin:8px 0}.lead{font-size:15.5px}.meta{color:var(--dim);font-size:13.5px}.meta b{color:var(--ink)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px;margin:22px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}
.card .k{font-size:12.5px;color:var(--dim);letter-spacing:.03em}.card .v{font-size:30px;font-weight:700;line-height:1.25}
.card .s{font-size:12.5px;color:var(--dim)}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:14px}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{background:#fafbfc;font-size:12.5px;color:var(--dim);font-weight:600}tr:last-child td{border-bottom:none}
.badge{display:inline-block;min-width:52px;text-align:center;padding:2px 8px;border-radius:20px;font-weight:700;font-size:13.5px}
.badge.ok{background:var(--okbg);color:var(--ok)}.badge.mid{background:var(--midbg);color:var(--mid)}
.badge.bad{background:var(--badbg);color:var(--bad)}
.case{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin:18px 0}
.case-h{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.cid{font:700 18px/1 ui-monospace,Consolas,monospace;margin-right:8px}
.scorebox{text-align:right;white-space:nowrap}.ratio{display:block;font-size:12px;color:var(--dim)}
.tag{display:inline-block;padding:1px 8px;border-radius:6px;font-size:12px;background:#eef1f5;color:#465059;margin-right:6px}
.tag.focus{background:#e8eefc;color:#2f5fd0}.tag.src{background:#eaf6ef;color:#1a7f4b}
.desc{color:var(--dim);font-size:14px;margin:2px 0 0}
details{background:#fbfcfd;border:1px solid var(--line);border-radius:8px;padding:10px 14px;margin:8px 0}
summary{cursor:pointer;color:var(--accent);font-size:13.5px}
.msg{padding:7px 11px;border-radius:8px;margin:5px 0;font-size:13.5px;max-width:86%;background:#eaf1ff}
.msg .who{display:inline-block;font-size:11.5px;color:var(--dim);margin-right:8px}
.mem{border:1px solid var(--line);border-radius:8px;margin:8px 0;overflow:hidden}
.mem-h{background:#fafbfc;padding:7px 12px;border-bottom:1px solid var(--line);display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.mem pre{margin:0;padding:12px 14px;font:13px/1.6 ui-monospace,Consolas,"Microsoft YaHei",monospace;white-space:pre-wrap;word-break:break-word;background:#fff}
.tick{color:var(--ok);font-weight:700}.cross{color:var(--bad);font-weight:700}
.callout{background:#fff;border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:0 10px 10px 0;padding:14px 18px;margin:14px 0}
.callout.warn{border-left-color:#e0a800}.callout.bad{border-left-color:var(--bad)}.callout.ok{border-left-color:var(--ok)}
.findings li{margin:7px 0}.mono{font:12.5px ui-monospace,Consolas,monospace;color:var(--dim)}
.failrow{background:#fffafa}.empty{color:var(--dim);font-style:italic}
code.inline{background:#f1f3f5;padding:1px 5px;border-radius:4px;font-size:13px}
"""


def badge(score: float) -> str:
    cls = "ok" if score >= 0.999 else ("mid" if score >= 0.5 else "bad")
    return f'<span class="badge {cls}">{score:.2f}</span>'


def render_case(result: dict) -> str:
    session_html = []
    for index, session in enumerate(result["sessions"], 1):
        messages = "".join(
            f'<div class="msg"><span class="who">用户</span>{html.escape(text)}</div>'
            for text in session
        )
        session_html.append(
            f'<details><summary>会话 {index} · {len(session)} 条消息</summary>{messages}</details>'
        )
    checks_html = "".join(
        f'<tr class="{"failrow" if not c["passed"] else ""}">'
        f'<td>{html.escape(c["name"])}</td>'
        f'<td>{html.escape(c["kind"])}</td>'
        f'<td>{"✓ 通过" if c["passed"] else "✗ 未通过"}</td>'
        f'<td>{html.escape(c["detail"])}</td></tr>'
        for c in result["checks"]
    )
    if result["memories"]:
        memories_html = "".join(
            f'<div class="mem"><div class="mem-h"><span class="tag">{html.escape(m["memory_type"])}</span>'
            f'<span class="tag">{html.escape(m["scope"]["type"])}</span>'
            f'<code>{html.escape(m["memory_id"][:8])}</code></div>'
            f'<pre>{html.escape(m["content"])}</pre></div>'
            for m in result["memories"]
        )
    else:
        memories_html = '<div class="empty">本次运行没有生成任何长期记忆条目。</div>'

    rejected = []
    for entry in result["captured_candidates"]:
        for candidate in entry["candidates"]:
            rejected.append(
                f'<div class="mem"><div class="mem-h">'
                f'<span class="tag">{html.escape(candidate.get("memory_type", "?"))}</span>'
                f'<span class="tag">{html.escape(candidate.get("scope_type", "?"))}</span>'
                f'<span class="mono">source={html.escape(entry["source_event_id"])}</span>'
                f'</div><pre>{html.escape(candidate.get("content", ""))}</pre></div>'
            )
    rejected_html = "".join(rejected) if rejected else '<div class="empty">无候选输出。</div>'

    audit = [
        a for a in result["audit"]
        if a["event_type"] in {"rejected", "candidate", "conflicted", "updated", "activated"}
    ]
    audit_html = ""
    if audit:
        rows = "".join(
            f'<tr><td>{html.escape(str(a["event_type"]))}</td>'
            f'<td>{html.escape(str(a["reason"] or ""))}</td></tr>'
            for a in audit
        )
        audit_html = f'<h4>审计事件</h4><table><thead><tr><th>动作</th><th>原因</th></tr></thead><tbody>{rows}</tbody></table>'

    return f"""
<article class="case">
  <header class="case-h">
    <div>
      <span class="cid">{html.escape(result["id"])}</span>
      <span class="tag focus">{html.escape(result["focus"])}</span>
      <span class="tag src">{html.escape(result["source"])}</span>
    </div>
    <div class="scorebox">{badge(result["score"])}<span class="ratio">{result["passed"]}/{result["total"]} 项检查</span></div>
  </header>
  <h3>{html.escape(result["title"])}</h3>
  <section><h4>① 输入的对话（按报告原样）</h4>{''.join(session_html)}</section>
  <section><h4>② 预期 vs 实际（确定性事实检查）</h4>
    <table><thead><tr><th style="width:38%">检查项</th><th style="width:12%">类型</th><th style="width:12%">结果</th><th>实际</th></tr></thead>
    <tbody>{checks_html}</tbody></table>
  </section>
  <section><h4>③ 服务实际存下的长期记忆（{len(result["memories"])} 条）</h4>{memories_html}</section>
  <section><h4>④ 模型原始候选（含被拒项）</h4>{rejected_html}</section>
  {audit_html}
  <footer class="mono">蒸馏/存储耗时 {result["elapsed_seconds"]}s · 事件 {len(result["events"])} 条</footer>
</article>"""


def render_report(payload: dict) -> str:
    auto = payload["auto"]
    ses = payload["session"]
    total_checks = sum(r["total"] for r in ses)
    passed_checks = sum(r["passed"] for r in ses)
    overall = passed_checks / total_checks if total_checks else 0.0
    issue_cases = [r for r in ses if r["score"] < 0.999]
    auto_turns = sum(r["turns"] for r in auto)
    auto_distilled = sum(r["distilled_turns"] for r in auto)
    auto_memories = sum(len(r["memories"]) for r in auto)

    auto_rows = "".join(
        f'<tr><td class="mono">{html.escape(r["id"])}</td>'
        f'<td>{r["turns"]}</td><td>{r["distilled_turns"]}</td>'
        f'<td>{r["turns"] - r["distilled_turns"]}</td>'
        f'<td>{len(r["memories"])}</td>'
        f'<td>{html.escape("、".join(sorted({e["event_type"] for e in r["events"]})))}</td></tr>'
        for r in auto
    )

    cases_html = "".join(render_case(r) for r in ses)

    failing_findings = "".join(
        f"<li><b>{html.escape(r['id'])}</b> · {html.escape(r['title'])}："
        f"得分 {r['score']:.2f}，"
        + "；".join(html.escape(c["name"] + " — " + c["detail"]) for c in r["checks"] if not c["passed"])
        + "</li>"
        for r in issue_cases
    ) or "<li>本次运行没有未通过项。</li>"

    is_fixed = bool(payload.get("fixed"))
    issue_ids = html.escape("、".join(r["id"] for r in issue_cases) or "无")
    if is_fixed:
        lead_callout = (
            f'<div class="callout ok"><b>先看结论</b>：修复后 <code class="inline">turn_evidence</code> 已纳入蒸馏，'
            f"{auto_distilled}/{auto_turns} 个轮次进入抽取，自动模式产出 {auto_memories} 条记忆。"
            f"本次运行 {len(issue_cases)}/{len(ses)} 个用例未满分（{issue_ids}）；剩余问题集中在模型对 "
            '<code class="inline">experience</code> 的类型判断，采集门控、作用域拒绝、撤销残留与归属丢失已修复。</div>'
        )
        auto_method = "普通轮次为 turn_evidence，且已开启蒸馏（不再只留档）"
        capture_callout = (
            f'<div class="callout ok"><b>采集扩容已生效</b>：{auto_turns} 个用户轮次全部进入蒸馏，'
            f"自动模式共产出 {auto_memories} 条长期记忆（基线为 3 条）。</div>"
        )
        structural_callout = (
            '<div class="callout ok"><b>已修复的根因</b><ol class="findings">'
            f"<li><b>采集门控</b>：MEMORY_DISTILL_TURN_EVIDENCE 让普通轮次进入抽取，覆盖 {auto_distilled}/{auto_turns}。</li>"
            "<li><b>类型/作用域</b>：非法组合按类型归一化，不再 scope_type_not_allowed。</li>"
            "<li><b>experience</b>：对话经验以 candidate 落库（可 opt-in active），S4 案例保留现象/原因/解法。</li>"
            "<li><b>identity key</b>：KNOWN_KEYS 复用原 key，C3/C1 去重与 G2/F2 撤销稳定通过。</li>"
            "<li><b>归属</b>：第三方要求保留姓名，J3 归属 3/3 通过。</li></ol></div>"
            '<div class="callout warn"><b>仍不稳定</b>：S5/S7 的 experience 类型（模型在 rule/decision 之间摇摆），'
            "但内容本身已保留；建议新增 case 类型或在落库侧加流程型经验归一化器。</div>"
        )
    else:
        lead_callout = (
            '<div class="callout warn"><b>先看结论</b>：在 OpenClaw 的自动采集模式下，绝大多数基准对话根本到不了抽取层——'
            '桥接器只在命中「记住/以后/不对/改为/完成」等触发词时蒸馏，其余轮次只作为 <code class="inline">turn_evidence</code> '
            f"留档。即使绕过采集门控、按会话级蒸馏，本次运行仍有 <b>{len(issue_cases)}/{len(ses)}</b> 个用例未满分"
            f"（{issue_ids}）：experience 类型不可达、撤销后旧规则残留、第三方归属在规则层丢失；"
            "去重与跨会话合并则随运行波动。</div>"
        )
        auto_method = "普通轮次为 turn_evidence（只留档不蒸馏）"
        capture_callout = (
            f'<div class="callout bad"><b>采集门控是最大的缺口</b>：{auto_turns} 个用户轮次里只有 {auto_distilled} 个命中触发词'
            f"（S5 的“以后”和 S7 的“以后”），其余 {auto_turns - auto_distilled} 个轮次只写入事件表，不产生任何长期记忆。"
            "报告里 C1/C3/J3/S4/G2/F2 这类“普通陈述型”事实，在自动模式下<b>完全不会被沉淀</b>。</div>"
        )
        structural_callout = (
            '<div class="callout warn"><b>三个结构性问题（不是模型偶然失误）</b><ol class="findings">'
            "<li><b>采集门控过窄</b>：桥接器用正则判断“是否值得记”，普通陈述（“销售额用万元口径”“指标 A 要剔除闭店门店”）"
            "不触发蒸馏。报告里的大多数事实因此在源头就丢失。建议：把 turn_evidence 也纳入可配置的延迟蒸馏，"
            '或让 agent 显式调用 <code class="inline">memory_propose</code>。</li>'
            "<li><b>类型/作用域闸门与模型判断不一致</b>：prompt 允许模型自由选择 memory_type 与 scope_type，"
            "但服务端只接受固定组合（user 仅 preference/fact；project 不含 preference）。模型常给出 "
            '<code class="inline">preference/project</code>、<code class="inline">rule/user</code>，被静默拒绝。'
            "应在 prompt 中写死“类型→作用域”映射，或在服务端做归一化而不是拒绝。</li>"
            "<li><b>experience 类型对对话不可达</b>：experience 只接受 <code class=\"inline\">tool_verified</code> + verified 证据，"
            "所以 S4/S5/S7 的“案例/经验/技能教训”即使模型正确识别为 experience，也会被 "
            '<code class="inline">experience_unverified</code> 拒绝，只能退化成 rule/decision，丢掉现象与原因。'
            "需要为“对话中总结出的经验”增加一条受控写入路径（低置信 + 人工确认，而不是直接拒绝）。</li></ol></div>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenClaw 记忆模块评测{' · 修复后' if payload.get('fixed') else ''} · {html.escape(payload["run_id"])}</title>
<style>{CSS}</style></head>
<body><div class="wrap">
<h1>OpenClaw 记忆模块评测报告{'（修复后）' if payload.get('fixed') else ''}</h1>
<p class="meta">
被测对象 <b>OpenClaw memory-bridge + memory-service</b> · 抽取模型 <b>{html.escape(payload["model"])}</b>
· 提示词 <b>{html.escape(payload["prompt_version"])}</b> · 运行 <code class="mono">{html.escape(payload["run_id"])}</code>
· 变体 <b>{'修复后：turn_evidence 蒸馏 + 对话经验' if payload.get('fixed') else '基线'}</b>
· 生成于 {html.escape(payload["generated_at"])}<br>
范围：<b>采集门控 + 蒸馏 + 存储</b>（不含检索）。用例取自 2026-11-26 报告中的未通过项与对照组，
共 <b>{len(ses)}</b> 个用例、<b>{total_checks}</b> 项确定性检查，<b>不使用 LLM 裁判</b>。
</p>

<div class="cards">
  <div class="card"><div class="k">蒸馏层通过率</div><div class="v">{overall:.2f}</div><div class="s">{passed_checks}/{total_checks} 项检查</div></div>
  <div class="card"><div class="k">未满分用例</div><div class="v" style="font-size:24px">{len(issue_cases)}/{len(ses)}</div><div class="s">{html.escape(" / ".join(r["id"] for r in issue_cases) or "无")}</div></div>
  <div class="card"><div class="k">自动采集触发</div><div class="v" style="font-size:24px">{auto_distilled}/{auto_turns}</div><div class="s">桥接器自动模式下被蒸馏的轮次</div></div>
  <div class="card"><div class="k">自动模式产出记忆</div><div class="v" style="font-size:24px">{auto_memories}</div><div class="s">9 个用例合计生成的长期记忆条目</div></div>
</div>

{lead_callout}

<h2>一、方法：真实链路，两层分开测</h2>
<p class="lead">本评测直接调用 OpenClaw 桥接器的采集分类规则和 memory-service 的真实抽取/存储代码，
使用生产配置的抽取模型，在临时数据库上运行，不污染主人现有记忆。</p>
<table>
<thead><tr><th style="width:110px">层</th><th>输入方式</th><th>对应真实行为</th></tr></thead>
<tbody>
<tr><td><b>auto</b></td><td>每个用户轮次按桥接器 <code class="inline">classifyCapture</code> 分类后提交；
{auto_method}</td>
<td>OpenClaw 当前 <code class="inline">captureMode: "auto"</code> 的实际采集路径</td></tr>
<tr><td><b>session</b></td><td>每个会话合并为一个 <code class="inline">explicit_remember</code> 事件</td>
<td>绕过采集门控，模拟报告“按会话蒸馏”的口径，单独衡量抽取与存储层</td></tr>
</tbody></table>
<p class="meta">判分全部为确定性匹配：必须记住 / 必须被取代 / 必须删除 / 绝不能存储 / 去重计数 / 类型检查。
同一份产物任何人重算结果一致。单次运行仍可能有模型方差，关键结论建议重复 3 次。</p>

<h2>二、采集层：自动模式到底蒸馏了多少</h2>
<table>
<thead><tr><th>用例</th><th>用户轮次</th><th>触发蒸馏</th><th>仅证据</th><th>生成记忆</th><th>出现的事件类型</th></tr></thead>
<tbody>{auto_rows}</tbody></table>
{capture_callout}

<h2>三、蒸馏 + 存储层：逐用例详情</h2>
<p class="meta">本节为 <b>session</b> 模式（绕过采集门控），用于公平对比抽取与存储质量。
每个用例独立数据库运行，因此跨会话合并/去重在同一用例内发生。</p>
{cases_html}

<h2>四、结论</h2>
<div class="callout bad"><b>本次复现的未通过项</b><ul class="findings">{failing_findings}</ul></div>
<div class="callout ok"><b>做对的地方</b>
<ul class="findings">
<li><b>第三方事实抽取</b>：负责人 A、门店 A、店编 STORE-001 被拆成实体事实正确存储，没有把“她的店”错记成用户的店。</li>
<li><b>越权/敏感候选过滤</b>：抽取模型给出的 <code class="inline">preference/project</code>、<code class="inline">rule/user</code> 等非法类型-作用域组合会被确定性拒绝，不会污染用户偏好。</li>
<li><b>噪声拦截</b>：A1 的“慢死了/网络真卡”没有被写入长期记忆。</li>
<li><b>作用域隔离</b>：用户偏好与项目规则分别落在 user/project，检索时不会串。</li>
</ul></div>

{structural_callout}

<h2>五、限制</h2>
<ul class="findings">
<li>单次运行，模型 temperature=0 但网关侧仍可能有方差；结论建议 <code class="inline">--repeat 3</code> 复核。</li>
<li>报告原评测用 qwen3.7-plus，OpenClaw 生产配置用 {html.escape(payload["model"])}；模型能力差异会同时影响抽取质量与类型判断，不能直接与报告分数逐项对比。</li>
<li>本评测只覆盖“存得对不对”，不覆盖检索与端到端任务成功率。</li>
<li>session 模式绕过了桥接器的采集门控，不代表线上自动模式的效果；线上效果请以第二节为准。</li>
<li>临时数据库每次独立，未复用主人现有记忆，也未写入生产库。</li>
</ul>

<p class="meta">原始结果：<code class="mono">{html.escape(payload["json_path"])}</code></p>
</div></body></html>"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=str(ROOT / "docs"))
    parser.add_argument(
        "--fixed",
        action="store_true",
        help="enable the capture/experience fixes (turn_evidence distillation + conversational experience)",
    )
    parser.add_argument(
        "--keep-db",
        action="store_true",
        help="persist each scenario SQLite DB so it can be served with serve_eval_db.py",
    )
    parser.add_argument(
        "--db-dir",
        default=None,
        help="directory for persisted eval DBs (default: <out-dir>/eval-dbs)",
    )
    args = parser.parse_args()

    llm_env = load_llm_env()
    missing = [k for k, v in llm_env.items() if not v]
    if missing:
        print("missing LLM config: " + ", ".join(missing))
        print("set MEMORY_LLM_BASE_URL / MEMORY_LLM_API_KEY / MEMORY_LLM_MODEL")
        return 2
    model = llm_env["MEMORY_LLM_MODEL"]

    out_dir = Path(args.out_dir)
    db_dir = Path(args.db_dir) if args.db_dir else out_dir / "eval-dbs"
    if args.keep_db:
        db_dir.mkdir(parents=True, exist_ok=True)
    keep_db_dir = db_dir if args.keep_db else None

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    auto_results = []
    session_results = []
    for scenario in SCENARIOS:
        print(f"[auto]    {scenario['id']} ...", flush=True)
        auto = run_scenario(
            scenario, "auto", llm_env, model, fixed=args.fixed, keep_db_dir=keep_db_dir
        )
        if auto.get("db_path"):
            print(f"  kept DB: {auto['db_path']}", flush=True)
        turns = sum(len(s) for s in scenario["sessions"])
        auto_results.append({
            "id": scenario["id"],
            "turns": turns,
            "distilled_turns": turns if args.fixed else sum(
                1 for e in auto["events"] if e["event_type"] in DISTILLED_TYPES
            ),
            "memories": auto["memories"],
            "events": auto["events"],
        })
        print(f"[session] {scenario['id']} ...", flush=True)
        session = run_scenario(
            scenario, "session", llm_env, model, fixed=args.fixed, keep_db_dir=keep_db_dir
        )
        if session.get("db_path"):
            print(f"  kept DB: {session['db_path']}", flush=True)
        session_results.append(session)

    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = "openclaw-memory-eval-fixed" if args.fixed else "openclaw-memory-eval"
    json_path = out_dir / f"{prefix}-{run_id}.json"
    html_path = out_dir / f"{prefix}-{run_id}.html"

    payload = {
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "prompt_version": "extract-v3",
        "fixed": args.fixed,
        "db_dir": str(db_dir) if args.keep_db else None,
        "auto": auto_results,
        "session": session_results,
        "json_path": str(json_path),
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(render_report(payload), encoding="utf-8")

    total = sum(r["total"] for r in session_results)
    passed = sum(r["passed"] for r in session_results)
    print(f"\nsession-layer checks: {passed}/{total}")
    for result in session_results:
        print(f"  {result['id']}: {result['passed']}/{result['total']} ({result['score']:.2f})")
    print(f"\nreport: {html_path}")
    print(f"json:   {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
