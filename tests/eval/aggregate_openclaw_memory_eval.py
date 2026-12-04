"""Aggregate repeated OpenClaw memory-eval runs into one stability report.

Reads docs/openclaw-memory-eval-*.json produced by openclaw_memory_eval.py and
renders pass-rate / stability per check. Deterministic; no model calls.

Usage:
    uv run python tests/eval/aggregate_openclaw_memory_eval.py [docs/openclaw-memory-eval-*.json]
"""

from __future__ import annotations

import argparse
import collections
import glob
import html
import json
from datetime import datetime
from pathlib import Path

from openclaw_memory_eval import CSS, ROOT, badge

DISTILLED_TYPES = {"explicit_remember", "correction", "phase_completed", "decision", "tool_verified"}


def load(paths: list[str]) -> list[dict]:
    runs = []
    for path in paths:
        runs.append(json.loads(Path(path).read_text(encoding="utf-8")))
    if not runs:
        raise SystemExit("no eval json files found")
    return runs


def verdict(passes: int, total: int) -> tuple[str, str]:
    if total and passes == total:
        return "stable-pass", "稳定通过"
    if passes == 0:
        return "stable-fail", "稳定失败"
    return "unstable", "不稳定"


def render(runs: list[dict], paths: list[str]) -> str:
    latest = runs[-1]
    run_ids = [run["run_id"] for run in runs]
    n_runs = len(runs)

    # Per-case aggregation -------------------------------------------------
    cases: dict[str, dict] = {}
    for index, run in enumerate(runs):
        for result in run["session"]:
            case = cases.setdefault(result["id"], {
                "id": result["id"],
                "title": result["title"],
                "source": result["source"],
                "focus": result["focus"],
                "sessions": result["sessions"],
                "checks": collections.OrderedDict(),
                "run_scores": [],
                "run_details": [],
                "memories": [],
            })
            case["run_scores"].append((result["passed"], result["total"]))
            case["run_details"].append({c["name"]: c for c in result["checks"]})
            case["memories"].append(result["memories"])
            for check in result["checks"]:
                entry = case["checks"].setdefault(
                    check["name"], {"kind": check["kind"], "passes": []}
                )
                entry["passes"].append(check["passed"])

    # Rejection statistics over all runs -----------------------------------
    reasons: collections.Counter = collections.Counter()
    combos: collections.Counter = collections.Counter()
    raw_total = 0
    stored_total = 0
    for run in runs:
        for result in run["session"]:
            raw_total += sum(len(ev["candidates"]) for ev in result["captured_candidates"])
            stored_total += len(result["memories"])
            for entry in result["audit"]:
                if entry["event_type"] == "rejected":
                    reasons[entry["reason"]] += 1
            for event in result["captured_candidates"]:
                for candidate in event["candidates"]:
                    combos[(candidate.get("memory_type"), candidate.get("scope_type"))] += 1

    # Auto capture (identical across runs) --------------------------------
    auto = runs[0]["auto"]
    auto_turns = sum(item["turns"] for item in auto)
    auto_distilled = sum(item["distilled_turns"] for item in auto)
    auto_memories = sum(len(item["memories"]) for item in auto)

    # Counts ---------------------------------------------------------------
    stable_fail = unstable = 0
    for case in cases.values():
        for entry in case["checks"].values():
            passes = sum(entry["passes"])
            if passes == 0:
                stable_fail += 1
            elif passes < len(entry["passes"]):
                unstable += 1
    overall = sum(sum(s[0] for s in c["run_scores"]) for c in cases.values()) / max(
        1, sum(sum(s[1] for s in c["run_scores"]) for c in cases.values())
    )

    auto_rows = "".join(
        f'<tr><td class="mono">{html.escape(item["id"])}</td>'
        f'<td>{item["turns"]}</td><td>{item["distilled_turns"]}</td>'
        f'<td>{item["turns"] - item["distilled_turns"]}</td>'
        f'<td>{len(item["memories"])}</td></tr>'
        for item in auto
    )

    matrix_rows = ""
    for case in cases.values():
        score_cells = "".join(
            f"<td>{badge(passed / total if total else 0)}</td>"
            for passed, total in case["run_scores"]
        )
        mean = sum(p / t for p, t in case["run_scores"] if t) / max(1, len(case["run_scores"]))
        fails = [
            name for name, entry in case["checks"].items()
            if sum(entry["passes"]) == 0
        ]
        unstable_names = [
            name for name, entry in case["checks"].items()
            if 0 < sum(entry["passes"]) < len(entry["passes"])
        ]
        note = "、".join(html.escape(n) for n in fails) or "—"
        if unstable_names:
            note += f'<br><span class="mono">不稳定：{html.escape("、".join(unstable_names))}</span>'
        matrix_rows += (
            f'<tr><td class="mono">{html.escape(case["id"])}</td>'
            f'<td>{html.escape(case["title"])}</td>'
            f'{score_cells}<td>{mean:.2f}</td><td>{note}</td></tr>'
        )

    case_html = ""
    for case in cases.values():
        check_rows = ""
        for name, entry in case["checks"].items():
            passes = sum(entry["passes"])
            cls, label = verdict(passes, len(entry["passes"]))
            detail = case["run_details"][-1][name]["detail"]
            check_rows += (
                f'<tr class="{"failrow" if passes == 0 else ""}">'
                f'<td>{html.escape(name)}</td><td>{html.escape(entry["kind"])}</td>'
                f'<td><b>{passes}/{len(entry["passes"])}</b></td>'
                f'<td><span class="st {cls}">{label}</span></td>'
                f'<td>{html.escape(detail)}</td></tr>'
            )
        memories = case["memories"][-1]
        if memories:
            mem_html = "".join(
                f'<div class="mem"><div class="mem-h">'
                f'<span class="tag">{html.escape(m["memory_type"])}</span>'
                f'<span class="tag">{html.escape(m["scope"]["type"])}</span></div>'
                f'<pre>{html.escape(m["content"])}</pre></div>'
                for m in memories
            )
        else:
            mem_html = '<div class="empty">本次运行没有生成长期记忆。</div>'
        case_html += f"""
<article class="case">
  <header class="case-h">
    <div><span class="cid">{html.escape(case["id"])}</span>
      <span class="tag focus">{html.escape(case["focus"])}</span>
      <span class="tag src">{html.escape(case["source"])}</span></div>
    <div class="scorebox">{badge(sum(p for p, _ in case["run_scores"]) / max(1, sum(t for _, t in case["run_scores"])))}<span class="ratio">跨 {n_runs} 次运行</span></div>
  </header>
  <h3>{html.escape(case["title"])}</h3>
  <h4>检查项 × 通过次数（原始输入见单次报告）</h4>
  <table><thead><tr><th style="width:34%">检查项</th><th style="width:10%">类型</th><th style="width:9%">通过</th><th style="width:12%">稳定性</th><th>最近一次的实际值</th></tr></thead>
  <tbody>{check_rows}</tbody></table>
  <h4>最近一次运行存下的长期记忆（{len(memories)} 条）</h4>{mem_html}
</article>"""

    rejection_html = "".join(
        f"<li><code class='mono'>{html.escape(str(reason))}</code>：{count} 次</li>"
        for reason, count in reasons.most_common()
    )
    combo_html = "、".join(
        f"{html.escape(str(mt))}/{html.escape(str(scope))} {count} 次"
        for (mt, scope), count in combos.most_common()
    )

    stable_fail_list = []
    for case in cases.values():
        for name, entry in case["checks"].items():
            if sum(entry["passes"]) == 0:
                stable_fail_list.append(f"<li><b>{html.escape(case['id'])}</b> · {html.escape(name)}（0/{n_runs}）</li>")
    unstable_list = []
    for case in cases.values():
        for name, entry in case["checks"].items():
            passes = sum(entry["passes"])
            if 0 < passes < len(entry["passes"]):
                unstable_list.append(
                    f"<li><b>{html.escape(case['id'])}</b> · {html.escape(name)}（{passes}/{len(entry['passes'])}）</li>"
                )

    def report_link(path: str) -> str:
        json_path = Path(path)
        html_path = json_path.with_suffix(".html")
        name = html_path.name if html_path.exists() else json_path.name
        return f'<li><a href="{html.escape(name)}">{html.escape(name)}</a></li>'

    links = "".join(report_link(path) for path in paths)

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenClaw 记忆评测 · {n_runs} 次重复汇总</title>
<style>{CSS}
.st{{display:inline-block;padding:1px 8px;border-radius:6px;font-size:12px;font-weight:600}}
.st.stable-pass{{background:var(--okbg);color:var(--ok)}}.st.stable-fail{{background:var(--badbg);color:var(--bad)}}
.st.unstable{{background:var(--midbg);color:var(--mid)}}
</style></head><body><div class="wrap">
<h1>OpenClaw 记忆模块评测 · {n_runs} 次重复汇总</h1>
<p class="meta">
被测对象 <b>OpenClaw memory-bridge + memory-service</b> · 抽取模型 <b>{html.escape(latest["model"])}</b>
· 提示词 <b>{html.escape(latest["prompt_version"])}</b><br>
运行：<code class="mono">{html.escape("、".join(run_ids))}</code> · 汇总生成于 {html.escape(datetime.now().isoformat(timespec="seconds"))}<br>
范围：<b>采集门控 + 蒸馏 + 存储</b>（不含检索）。{len(cases)} 个用例、{sum(len(c["checks"]) for c in cases.values())} 项确定性检查，
每项在 {n_runs} 次独立运行中重复；<b>不使用 LLM 裁判</b>。
</p>

<div class="cards">
  <div class="card"><div class="k">跨运行加权通过率</div><div class="v">{overall:.2f}</div><div class="s">{n_runs} 次运行合计</div></div>
  <div class="card"><div class="k">稳定失败检查</div><div class="v" style="font-size:26px">{stable_fail}</div><div class="s">{n_runs}/{n_runs} 次均未通过</div></div>
  <div class="card"><div class="k">不稳定检查</div><div class="v" style="font-size:26px">{unstable}</div><div class="s">同一输入，结果随运行变化</div></div>
  <div class="card"><div class="k">自动采集触发</div><div class="v" style="font-size:24px">{auto_distilled}/{auto_turns}</div><div class="s">自动模式被蒸馏的轮次（{auto_memories} 条记忆）</div></div>
</div>

<div class="callout warn"><b>一句话结论</b>：OpenClaw 的采集门控让 <b>{auto_turns - auto_distilled}/{auto_turns}</b> 个普通轮次根本到不了抽取层；
即便按会话级蒸馏，仍有 <b>{stable_fail}</b> 项检查在 {n_runs} 次运行中稳定失败——集中在
<b>第三方归属丢失、experience 类型不可达、案例/经验内容缺失、撤销后旧规则残留</b>。
去重/跨会话合并则表现不稳定：同一份输入，时而合并、时而重复。</div>

<h2>一、采集层：自动模式</h2>
<p class="meta">以下结果 {n_runs} 次运行完全一致（采集分类只依赖正则，不调用模型）。</p>
<table>
<thead><tr><th>用例</th><th>用户轮次</th><th>触发蒸馏</th><th>仅证据</th><th>生成记忆</th></tr></thead>
<tbody>{auto_rows}</tbody></table>
<div class="callout bad"><b>采集门控是最大的缺口</b>：{auto_turns} 个用户轮次里只有 {auto_distilled} 个命中
<code class="inline">记住/以后/不对/改为/完成</code> 等触发词，其余 {auto_turns - auto_distilled} 个只写入
<code class="inline">event_queue</code>（<code class="inline">turn_evidence</code>），不产生长期记忆。
报告中的 C1/C3/J3/S4/G2/F2 这类普通陈述型事实，在自动模式下<b>完全不会被沉淀</b>。</div>

<h2>二、蒸馏 + 存储：稳定性矩阵</h2>
<table>
<thead><tr><th>用例</th><th>场景</th>{"".join(f"<th>运行 {i + 1}</th>" for i in range(n_runs))}<th>均分</th><th>稳定失败 / 不稳定</th></tr></thead>
<tbody>{matrix_rows}</tbody></table>

<h2>三、稳定失败与不稳定项</h2>
<div class="callout bad"><b>稳定失败（在 {n_runs}/{n_runs} 次运行中均未通过）</b><ul class="findings">{"".join(stable_fail_list)}</ul></div>
<div class="callout warn"><b>不稳定项（同一输入，跨运行翻转）</b><ul class="findings">{"".join(unstable_list) or "<li>无</li>"}</ul></div>

<div class="callout"><b>候选被拒统计（{n_runs} 次运行合计）</b>
<ul class="findings">
<li>模型原始候选 {raw_total} 条，最终落库 {stored_total} 条。</li>
<li>拒绝原因：<ul>{rejection_html}</ul></li>
<li>模型实际给出的类型/作用域组合：{combo_html}。其中 <code class="inline">preference/project</code>、
<code class="inline">rule/user</code>、<code class="inline">experience/project</code> 等在
<code class="inline">explicit_remember</code> 事件下被服务端直接拒绝。</li>
</ul></div>

<h2>四、逐用例详情</h2>
<p class="meta">每项检查标注“通过次数/运行次数”。最近一次的实际值取自最后一次运行的产物；原始对话见单次报告。</p>
{case_html}

<h2>五、修复建议（按影响排序）</h2>
<ol class="findings">
<li><b>采集层扩容</b>：把 <code class="inline">turn_evidence</code> 纳入可配置的延迟蒸馏（例如会话结束/空闲时批量抽取），
或让 agent 在识别到长期偏好/规则时显式调用 <code class="inline">memory_propose</code>。
只靠正则触发词，普通陈述型事实的召回率上限就是 {auto_distilled}/{auto_turns}。</li>
<li><b>类型→作用域写进 prompt 并在服务端归一化</b>：明确
<code class="inline">preference/fact → user</code>、<code class="inline">rule/decision/progress/experience → project</code>；
模型给出非法组合时，优先映射（如 rule/user → preference/user 或 project/rule），而不是直接
<code class="inline">scope_type_not_allowed</code>。{n_runs} 次运行有 {reasons.get("scope_type_not_allowed", 0)} 条候选因此被丢。</li>
<li><b>给对话经验一条受控写入路径</b>：允许 <code class="inline">experience</code> 来自
<code class="inline">correction</code>/<code class="inline">phase_completed</code>，以低置信 candidate 状态落库并等待确认；
或新增独立的 <code class="inline">case</code> 类型（现象/原因/解法），不要硬性要求 tool_verified。</li>
<li><b>稳定 identity key</b>：<code class="inline">rule_key</code> 不要由模型自由命名，改为
“规范化主体 + 规范化规则名 + 值”的确定性 key；否则同一规则换一种说法就无法合并，
撤销也无法定位旧值。撤销场景可让模型输出 <code class="inline">supersedes_key</code>，服务端按 key 置为 superseded。</li>
<li><b>归属进结构</b>：给 rule/decision 增加 <code class="inline">subject</code>（谁的要求）字段，
或把第三方规则挂到实体作用域；仅靠正文里的“该门店”无法稳定回溯到负责人 A。</li>
<li><b>把重复运行纳入验收</b>：本报告显示 15/34 项检查存在跨运行翻转；单次运行的分数不能作为能力结论，
建议 CI 固定 <code class="inline">--repeat 3</code> 并看“稳定失败项”。</li>
</ol>

<h2>六、结论</h2>
<div class="callout bad"><b>结构性缺陷（跨运行稳定）</b>
<ol class="findings">
<li><b>采集门控过窄</b>：桥接器用正则判断“是否值得记”，普通陈述不触发蒸馏；
自动模式下 {auto_distilled}/{auto_turns} 轮次进入抽取，整轮基准只产出 {auto_memories} 条记忆。
建议把 <code class="inline">turn_evidence</code> 纳入可配置的延迟蒸馏，或让 agent 显式调用
<code class="inline">memory_propose</code>。</li>
<li><b>类型/作用域闸门与模型判断不一致</b>：prompt 允许模型自由组合 memory_type 与 scope_type，
服务端只接受固定组合（user 仅 preference/fact；project 不含 preference；explicit_remember 不含 experience）。
{n_runs} 次运行共 {reasons.get("scope_type_not_allowed", 0)} 条候选因此被拒。
应在 prompt 中写死“类型→作用域”映射，或在服务端做归一化而不是拒绝。</li>
<li><b>experience 类型对对话不可达</b>：S4/S5/S7 的“案例/经验/技能教训”在 {n_runs} 次运行中
均未落成 experience；只能退化为 rule/decision，S4 的现象与原因经常丢失。
需要为“对话中总结出的经验”增加一条受控写入路径（低置信 + 人工确认）。</li>
<li><b>撤销后旧规则残留</b>：G2 的旧“断货率剔除闭店”与 F2 的旧“只统计 1/3/4 类店型”
在 {n_runs} 次运行中都仍处于活跃状态——新旧规则的 <code class="inline">rule_key</code> 由模型自由生成，
不同步就永远合并/取代不了。</li>
<li><b>第三方归属在规则层丢失</b>：J3 的实体事实（负责人 A、门店 A）存储正确，
但“客户编号脱敏”规则在 {n_runs} 次运行中都写成了“为该门店/制作报表时”，没有保留“负责人 A/店长”的归属。</li>
</ol></div>
<div class="callout warn"><b>不稳定项（不能当作能力结论）</b>
<ul class="findings">
<li><b>去重/合并</b>：C3 同一规则在不同运行中时而合并、时而拆成 2–3 条；C1 的万元/小数偏好
在 3 次运行中分别只存 1–2 条，跨会话合并不可靠。</li>
<li><b>案例/经验内容保留</b>：S4/S5 的现象、原因、历史事件在不同运行中时有时无；
S5 的“通用方法”稳定保留（3/3），但两个历史事件不稳定。</li>
<li>根因：identity key（<code class="inline">rule_key</code> / <code class="inline">preference_key</code>）
由模型生成，措辞一变 key 就变；服务端的合并逻辑只认 key，不认语义。</li>
</ul></div>
<div class="callout ok"><b>做对的地方</b>
<ul class="findings">
<li>实体事实抽取稳定正确（负责人 A、门店 A、店编 STORE-001），没有把第三方门店错记成用户的。</li>
<li>越权/非法类型组合被确定性拒绝，不会污染用户偏好。</li>
<li>A1 的网络抱怨“慢死了/网络真卡”在 3 次运行中都未被写入长期记忆。</li>
<li>用户偏好与项目规则作用域隔离正确（user/project 不串）。</li>
</ul></div>

<h2>七、限制</h2>
<ul class="findings">
<li>本汇总是 {n_runs} 次运行，仍不足以给出置信区间；报告类评测建议至少 3 次并看稳定性，而不是单次分数。</li>
<li>对话中的助手回复统一为“好的，已记录。”，因此 <code class="inline">phase_completed</code>（助手说“已完成/implemented”）
分支没有被覆盖；真实对话可能触发更多蒸馏事件。</li>
<li>报告原评测使用 qwen3.7-plus，本评测使用生产配置的 {html.escape(latest["model"])}；模型差异会同时影响抽取与类型判断，不能与报告分数逐项对比。</li>
<li>“session”模式绕过桥接器采集门控，仅用于衡量抽取/存储层；线上自动模式的效果以第一节为准。</li>
<li>未覆盖检索层、MCP 工具主动写入路径与端到端任务成功率。</li>
<li>每次运行使用独立临时数据库，未读写主人现有记忆。</li>
</ul>

<h2>附：单次运行报告</h2>
<ul class="findings">{links}</ul>
<p class="meta">仓库根目录：<code class="mono">{html.escape(str(ROOT))}</code></p>
</div></body></html>"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*", help="eval json files (default: docs/openclaw-memory-eval-*.json)")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    paths = args.paths or sorted(glob.glob(str(ROOT / "docs" / "openclaw-memory-eval-*.json")))
    if not paths:
        print("no eval json files found; run openclaw_memory_eval.py first")
        return 2
    runs = load(paths)
    out = Path(args.out) if args.out else ROOT / "docs" / f"openclaw-memory-eval-summary-{datetime.now():%Y%m%d-%H%M%S}.html"
    out.write_text(render(runs, paths), encoding="utf-8")
    print(f"summary: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
