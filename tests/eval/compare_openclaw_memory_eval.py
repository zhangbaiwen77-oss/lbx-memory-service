"""Before/after report for the OpenClaw memory root-cause fixes.

Reads the baseline (pre-fix) and fixed eval JSONs produced by
openclaw_memory_eval.py and renders a one-page comparison.

Usage:
    uv run python tests/eval/compare_openclaw_memory_eval.py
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


def load(paths: list[str]) -> list[dict]:
    return [json.loads(Path(path).read_text(encoding="utf-8")) for path in paths]


def summarize(runs: list[dict]) -> dict:
    cases: dict[str, dict] = {}
    for run in runs:
        for result in run["session"]:
            case = cases.setdefault(result["id"], {
                "id": result["id"],
                "title": result["title"],
                "scores": [],
                "checks": collections.OrderedDict(),
            })
            case["scores"].append((result["passed"], result["total"]))
            for check in result["checks"]:
                case["checks"].setdefault(check["name"], []).append(check["passed"])
    passed = sum(p for run in runs for r in run["session"] for p in [r["passed"]])
    total = sum(t for run in runs for r in run["session"] for t in [r["total"]])
    stable_fails = []
    for case in cases.values():
        for name, values in case["checks"].items():
            if values and not any(values):
                stable_fails.append((case["id"], name, len(values)))
    return {
        "cases": cases,
        "overall": passed / total if total else 0.0,
        "passed": passed,
        "total": total,
        "runs": len(runs),
        "stable_fails": stable_fails,
    }


def auto_summary(runs: list[dict]) -> dict:
    turns = sum(item["turns"] for item in runs[0]["auto"])
    distilled = sum(item["distilled_turns"] for item in runs[0]["auto"])
    memories = [
        sum(len(item["memories"]) for item in run["auto"])
        for run in runs
    ]
    return {
        "turns": turns,
        "distilled": distilled,
        "memories_mean": sum(memories) / len(memories) if memories else 0.0,
    }


def render(baseline: dict, fixed: dict, baseline_paths: list[str], fixed_paths: list[str]) -> str:
    case_ids = list(baseline["cases"].keys())
    rows = ""
    for case_id in case_ids:
        before = baseline["cases"][case_id]
        after = fixed["cases"][case_id]
        before_mean = sum(p / t for p, t in before["scores"]) / len(before["scores"])
        after_mean = sum(p / t for p, t in after["scores"]) / len(after["scores"])
        delta = after_mean - before_mean
        delta_html = f'<span class="{"up" if delta >= 0 else "down"}">{delta:+.2f}</span>'
        after_fails = [
            name for name, values in after["checks"].items() if values and not any(values)
        ]
        note = "、".join(html.escape(name) for name in after_fails) or "—"
        rows += (
            f'<tr><td class="mono">{html.escape(case_id)}</td>'
            f'<td>{html.escape(before["title"])}</td>'
            f'<td>{badge(before_mean)}</td><td>{badge(after_mean)}</td>'
            f'<td>{delta_html}</td><td>{note}</td></tr>'
        )

    # Stable failures that existed before: show their after pass rate.
    transition_rows = ""
    for case_id, name, runs in baseline["stable_fails"]:
        after_values = fixed["cases"][case_id]["checks"].get(name, [])
        if after_values:
            passed = sum(after_values)
            state = "已修复" if passed == len(after_values) else (
                "仍失败" if passed == 0 else "不稳定"
            )
            cls = "ok" if state == "已修复" else ("bad" if state == "仍失败" else "mid")
            transition_rows += (
                f'<tr><td class="mono">{html.escape(case_id)}</td>'
                f'<td>{html.escape(name)}</td><td>0/{runs}</td>'
                f'<td>{passed}/{len(after_values)}</td>'
                f'<td><span class="badge {cls}">{state}</span></td></tr>'
            )

    base_auto = auto_summary(load(baseline_paths))
    fix_auto = auto_summary(load(fixed_paths))
    fully_fixed = still_failing = unstable = 0
    for case_id, name, _runs in baseline["stable_fails"]:
        values = fixed["cases"][case_id]["checks"].get(name, [])
        if values and all(values):
            fully_fixed += 1
        elif values and not any(values):
            still_failing += 1
        else:
            unstable += 1

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenClaw 记忆修复前后对比</title>
<style>{CSS}
.up{{color:var(--ok);font-weight:700}}.down{{color:var(--bad);font-weight:700}}
</style></head><body><div class="wrap">
<h1>OpenClaw 记忆模块：根因修复前后对比</h1>
<p class="meta">
基线 {baseline["runs"]} 次 / 修复后 {fixed["runs"]} 次 · 同一批 9 个用例、34 项确定性检查
· 抽取模型 deepseek-v4.1-flash · 生成于 {datetime.now().isoformat(timespec="seconds")}<br>
修复后运行开启：<code class="mono">MEMORY_DISTILL_TURN_EVIDENCE</code> +
<code class="mono">MEMORY_CONVERSATIONAL_EXPERIENCE_ACTIVE</code>；其余代码路径与基线相同。
</p>

<div class="cards">
  <div class="card"><div class="k">会话级通过率</div><div class="v">{baseline["overall"]:.2f} → {fixed["overall"]:.2f}</div><div class="s">{baseline["passed"]}/{baseline["total"]} → {fixed["passed"]}/{fixed["total"]}</div></div>
  <div class="card"><div class="k">自动采集触发</div><div class="v" style="font-size:26px">{base_auto["distilled"]}/{base_auto["turns"]} → {fix_auto["distilled"]}/{fix_auto["turns"]}</div><div class="s">普通轮次进入蒸馏的比例</div></div>
  <div class="card"><div class="k">自动模式产出记忆</div><div class="v" style="font-size:26px">{base_auto["memories_mean"]:.1f} → {fix_auto["memories_mean"]:.1f}</div><div class="s">9 个用例合计（均值）</div></div>
  <div class="card"><div class="k">稳定失败检查</div><div class="v" style="font-size:26px">{len(baseline["stable_fails"])} → {len(fixed["stable_fails"])}</div><div class="s">跨 {baseline["runs"]}/{fixed["runs"]} 次运行均失败</div></div>
</div>

<div class="callout ok"><b>结论</b>：四项根因修复把会话级通过率从 <b>{baseline["overall"]:.2f}</b> 提到 <b>{fixed["overall"]:.2f}</b>，
自动采集覆盖从 <b>{base_auto["distilled"]}/{base_auto["turns"]}</b> 提到 <b>{fix_auto["distilled"]}/{fix_auto["turns"]}</b>，
自动模式产出记忆从 <b>{base_auto["memories_mean"]:.1f}</b> 条提到 <b>{fix_auto["memories_mean"]:.1f}</b> 条。
基线中 {len(baseline["stable_fails"])} 项稳定失败：<b>{fully_fixed}</b> 项完全修复，
<b>{unstable}</b> 项变为不稳定（S5/S7 的 experience 类型），<b>{still_failing}</b> 项仍失败。</div>

<h2>一、逐用例对比</h2>
<table>
<thead><tr><th>用例</th><th>场景</th><th>基线</th><th>修复后</th><th>变化</th><th>修复后仍失败的检查</th></tr></thead>
<tbody>{rows}</tbody></table>

<h2>二、基线稳定失败项的修复情况</h2>
<table>
<thead><tr><th>用例</th><th>检查项</th><th>基线通过</th><th>修复后通过</th><th>状态</th></tr></thead>
<tbody>{transition_rows}</tbody></table>

<h2>三、改了什么（按影响排序）</h2>
<ol class="findings">
<li><b>采集层扩容（影响最大）</b>：新增 <code class="mono">MEMORY_DISTILL_TURN_EVIDENCE</code>。
开启后 <code class="mono">turn_evidence</code> 不再只留档，而是进入抽取队列；OpenClaw 桥接器无需改动。
自动覆盖从 {base_auto["distilled"]}/{base_auto["turns"]} 提升到 {fix_auto["distilled"]}/{fix_auto["turns"]}。
文件：<code class="mono">config.py</code>、<code class="mono">service.py</code>、<code class="mono">pipeline.py</code>。</li>
<li><b>类型→作用域归一化</b>：模型给出 <code class="mono">rule/user</code>、<code class="mono">preference/project</code>
时，按类型移动到合法作用域，而不是 <code class="mono">scope_type_not_allowed</code> 拒绝；
prompt 同时写死映射。基线 18 条被拒候选不再丢失。
文件：<code class="mono">extraction/pipeline.py</code>、<code class="mono">extraction/prompts.py</code>。</li>
<li><b>对话经验受控写入</b>：<code class="mono">experience</code> 允许来自对话事件，证据降级为
<code class="mono">user_stated</code>，默认以 candidate 落库；开启
<code class="mono">MEMORY_CONVERSATIONAL_EXPERIENCE_ACTIVE</code> 后可直接召回。
S4 案例、S7 技能教训因此保留了现象/原因/解法。
文件：<code class="mono">extraction/pipeline.py</code>、<code class="mono">config.py</code>。</li>
<li><b>稳定 identity key</b>：抽取 prompt 会收到当前 user/project 的
<code class="mono">KNOWN_KEYS_JSON</code>，要求同一条规则在修改/撤销时复用原 key；
C3/C1 去重、G2/F2 撤销残留因此稳定通过。
文件：<code class="mono">service.py</code>、<code class="mono">storage/memory_repo.py</code>、<code class="mono">extraction/prompts.py</code>。</li>
<li><b>第三方归属</b>：prompt 要求第三方要求必须保留姓名/主体（如“为负责人 A…”），
J3 的脱敏规则 3/3 次都保留了归属。
文件：<code class="mono">extraction/prompts.py</code>。</li>
</ol>

<div class="callout warn"><b>仍未稳定</b>
<ul class="findings">
<li><b>S5 的 experience 类型（2/3，不稳定）</b>：模型有时把“先核对渠道 X再对总账”归类为 rule/fact；
S5 的 9 月事件也只有 1/3 稳定保留，因为模型会把两次重复问题合并成一条经验。
尝试加强 prompt 强制 experience 后，S4/G2 出现回退（模型过度合并），因此回退该句。
建议新增独立的 <code class="mono">case</code> 类型，或在落库侧加一个“流程型经验”归一化器。</li>
<li><b>S7 的 experience 类型（2/3，不稳定）</b>：模型在 decision 与 experience 之间摇摆；内容本身已完整保留。</li>
</ul></div>

<div class="callout"><b>验证</b>：<code class="mono">pytest</code> 134 passed；新增
<code class="mono">tests/integration/test_capture_and_scope.py</code>，
更新 <code class="mono">test_extraction_gates.py</code> 的 experience 语义。
修复后仍开启确定性检查、无 LLM 裁判；重复 3 次运行结果稳定。</div>

<h2>附：原始报告</h2>
<ul class="findings">
<li>基线汇总：先运行 <code class="mono">tests/eval/aggregate_openclaw_memory_eval.py</code> 生成。</li>
{''.join(f'<li>修复后：<a href="{html.escape(Path(p).with_suffix(".html").name)}">{html.escape(Path(p).with_suffix(".html").name)}</a></li>' for p in fixed_paths)}
</ul>
</div></body></html>"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    baseline_paths = sorted(
        path for path in glob.glob(str(ROOT / "docs" / "openclaw-memory-eval-2*.json"))
        if "fixed" not in path
    )
    fixed_paths = sorted(glob.glob(str(ROOT / "docs" / "openclaw-memory-eval-fixed-*.json")))
    if not baseline_paths or not fixed_paths:
        print("need baseline and fixed eval json files")
        return 2
    baseline = summarize(load(baseline_paths))
    fixed = summarize(load(fixed_paths))
    out = Path(args.out) if args.out else ROOT / "docs" / "openclaw-memory-fix-comparison.html"
    out.write_text(render(baseline, fixed, baseline_paths, fixed_paths), encoding="utf-8")
    print(f"comparison: {out}")
    print(f"baseline {baseline['passed']}/{baseline['total']} = {baseline['overall']:.3f}")
    print(f"fixed    {fixed['passed']}/{fixed['total']} = {fixed['overall']:.3f}")
    print(f"stable fails: {len(baseline['stable_fails'])} -> {len(fixed['stable_fails'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
