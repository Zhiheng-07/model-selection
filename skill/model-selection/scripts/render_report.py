#!/usr/bin/env python3
"""双格式选型报告生成脚本（纯标准库，Python 3.8+）。

从同一份 stats.py --json 统计数据（＋可选元数据 JSON）同时生成：
  1. 飞书可读的 Markdown 报告（07-选型报告.md）
  2. 单文件离线可汇报 HTML（07-选型报告.html，含内联 SVG「质量 × 实测单次成功费用」散点图与专业术语白话注释）

用法：
  python3 scripts/render_report.py \
    --stats 06-调用点成绩/AIN-01-1.json ... \
    [--meta 06-调用点成绩/report_meta.json] \
    --md 07-选型报告.md --html 07-选型报告.html
"""
import argparse
import json
import os
from html import escape


def pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def fmt_sec(ms):
    return "—" if ms is None else f"{ms / 1000:.2f}s"


def fmt_cost(x):
    return "不可计算" if x is None else f"{x:.4f} 元"


def build_scatter_svg(node_data, meta_node):
    """生成单调用点内联 SVG「质量 × 实测单次成功费用」散点图。"""
    W, H = 760, 340
    ML, MR, MT, MB = 66, 36, 34, 52
    PW, PH = W - ML - MR, H - MT - MB

    ref_id = node_data.get("ref_config_id")
    base_id = (meta_node or {}).get("baseline_config_id")
    q_floor = (meta_node or {}).get("quality_floor")  # e.g. 0.90

    pts = [c for c in node_data.get("configs", []) if c.get("quality") is not None and c.get("cost_per_success") is not None]
    if not pts:
        return '<p class="muted">暂无可绘制散点图的有效实测数据。</p>'

    max_cost = max(c["cost_per_success"] for c in pts)
    if max_cost <= 0:
        max_cost = 0.01
    max_cost *= 1.18
    min_q = max(0.0, min(c["quality"] for c in pts) - 0.08)
    if q_floor is not None:
        min_q = max(0.0, min(min_q, q_floor - 0.05))
    max_q = 1.0

    def sx(cost):
        return ML + (cost / max_cost) * PW

    def sy(q):
        span = max(0.05, max_q - min_q)
        return MT + PH - ((q - min_q) / span) * PH

    elems = []
    # 背景网格
    for k in range(5):
        qv = min_q + (max_q - min_q) * k / 4.0
        yy = sy(qv)
        elems.append(f'<line x1="{ML}" y1="{yy:.1f}" x2="{ML + PW}" y2="{yy:.1f}" class="grid"/>')
        elems.append(f'<text x="{ML - 8}" y="{yy + 4:.1f}" text-anchor="end" class="ax">{qv * 100:.0f}%</text>')
    for k in range(5):
        cv = max_cost * k / 4.0
        xx = sx(cv)
        elems.append(f'<line x1="{xx:.1f}" y1="{MT}" x2="{xx:.1f}" y2="{MT + PH}" class="grid"/>')
        elems.append(f'<text x="{xx:.1f}" y="{MT + PH + 18}" text-anchor="middle" class="ax">{cv:.4f}</text>')

    # 坐标轴
    elems.append(f'<line x1="{ML}" y1="{MT}" x2="{ML}" y2="{MT + PH}" class="axis"/>')
    elems.append(f'<line x1="{ML}" y1="{MT + PH}" x2="{ML + PW}" y2="{MT + PH}" class="axis"/>')
    elems.append(f'<text x="{ML + PW / 2:.1f}" y="{H - 10}" text-anchor="middle" class="ax-title">实测单次成功任务费用（元，越左越省钱）</text>')
    elems.append(f'<text x="18" y="{MT + PH / 2:.1f}" text-anchor="middle" class="ax-title" transform="rotate(-90 18 {MT + PH / 2:.1f})">质量得分（越高越好）</text>')

    # 达标底线（水平虚线）
    if q_floor is not None and min_q <= q_floor <= max_q:
        yy = sy(q_floor)
        elems.append(f'<line x1="{ML}" y1="{yy:.1f}" x2="{ML + PW}" y2="{yy:.1f}" class="ref-q"/>')
        elems.append(f'<text x="{ML + PW - 4}" y="{yy - 6:.1f}" text-anchor="end" class="ref-ql">质量底线 {q_floor * 100:.0f}%</text>')

    # 参照模型 100% 价格线（垂直虚线）
    ref_row = next((c for c in pts if c["config_id"] == ref_id), None)
    if ref_row:
        rx = sx(ref_row["cost_per_success"])
        elems.append(f'<line x1="{rx:.1f}" y1="{MT}" x2="{rx:.1f}" y2="{MT + PH}" class="ref-c"/>')
        elems.append(f'<text x="{rx - 4:.1f}" y="{MT + 14}" text-anchor="end" class="ref-cl">参照价格线 100%</text>')

    # 散点 + 标签
    for c in pts:
        cx, cy = sx(c["cost_per_success"]), sy(c["quality"])
        cid = c["config_id"]
        if cid == ref_id:
            cls, tag = "pt-ref", f"{cid}（参照）"
        elif cid == base_id:
            cls, tag = "pt-base", f"{cid}（基线）"
        else:
            cls, tag = "pt-cand", cid
        # 95% 质量误差棒
        if c.get("ci_low") is not None and c.get("ci_high") is not None:
            y1, y2 = sy(c["ci_high"]), sy(c["ci_low"])
            elems.append(f'<line x1="{cx:.1f}" y1="{y1:.1f}" x2="{cx:.1f}" y2="{y2:.1f}" class="errbar"/>')
        elems.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6" class="{cls}"/>')
        anchor = "end" if cx > ML + PW - 110 else "start"
        dx = -10 if anchor == "end" else 10
        elems.append(f'<text x="{cx + dx:.1f}" y="{cy + 4:.1f}" text-anchor="{anchor}" class="pt-lab">{escape(tag)}</text>')

    return (
        f'<svg class="scatter" viewBox="0 0 {W} {H}" role="img" aria-label="质量与实测单次成功费用散点图">'
        + "".join(elems)
        + "</svg>"
    )


def render_markdown(stats_list, meta):
    title = meta.get("title") or "模型选型报告"
    date = meta.get("date") or ""
    lines = [
        f"# {title}",
        "",
        f"> 生成日期：{date} ｜ 结论状态：{meta.get('status', '待拍板 3 确认')}",
        "",
        "## 一、核心结论一览",
        "",
        "| 调用点 | 推荐主用 | 推荐备用 | 实测单次成功费（相对参照） | 预计月费 | 封存题复核 | 风险与兜底说明 |",
        "|-|-|-|-|-|-|-|",
    ]
    nodes_meta = meta.get("nodes") or {}
    for st in stats_list:
        nd = st["node"]
        nm = nodes_meta.get(nd) or {}
        daily = nm.get("daily_calls")
        primary = nm.get("primary") or "（待拍板 3 选定）"
        backup = nm.get("backup") or "（待拍板 3 选定）"
        prow = next((c for c in st["configs"] if c["config_id"] == primary), None)
        cps = fmt_cost(prow["cost_per_success"]) if prow else "—"
        rel = f"（{pct(prow['rel_to_ref'])}）" if (prow and prow.get("rel_to_ref") is not None) else ""
        monthly = f"{prow['cost_per_success'] * daily * 30:,.0f} 元" if (prow and prow.get("cost_per_success") is not None and daily) else "—"
        lines.append(f"| `{nd}` | {primary} | {backup} | {cps}{rel} | {monthly} | {nm.get('holdout', '待复核')} | {nm.get('risk_note', '—')} |")

    lines += ["", "## 二、各调用点实测对比", ""]
    for st in stats_list:
        nd = st["node"]
        nm = nodes_meta.get(nd) or {}
        daily = nm.get("daily_calls")
        lines += [
            f"### 调用点：`{nd}`（参照：{st.get('ref_config_id') or '未指定'}）",
            "",
            "| 配置 | 独立题/组 | 质量（95% 区间） | 重复全过 / 条件稳定 | TTFT（P50/P95） | 耗时（P50/P95） | 超时报错率 | 实测单次成功费 | 相对参照 | 预计月费 |",
            "|-|-|-|-|-|-|-|-|-|-|",
        ]
        for c in st["configs"]:
            ci = f"{pct(c['ci_low'])}~{pct(c['ci_high'])}" if c.get("ci_low") is not None else "—"
            ttft = f"{fmt_sec(c['ttft_p50_ms'])}/{fmt_sec(c['ttft_p95_ms'])}" if c.get("ttft_p50_ms") is not None else "—"
            lat = f"{fmt_sec(c['latency_p50_ms'])}/{fmt_sec(c['latency_p95_ms'])}"
            monthly = f"{c['cost_per_success'] * daily * 30:,.0f} 元" if (c.get("cost_per_success") is not None and daily) else "—"
            lines.append(
                f"| {c['config_id']} | {c['questions']}/{c['groups']} | {pct(c['quality'])} ({ci}) | "
                f"{pct(c['full_repeat_pass'])} / {pct(c['cond_stability'])} | {ttft} | {lat} | "
                f"{pct(c['error_rate'])} | {fmt_cost(c['cost_per_success'])} | {pct(c.get('rel_to_ref'))} | {monthly} |"
            )
        for n in st.get("notes") or []:
            lines.append(f"- 注：{n}")
        lines.append("")

    sub_logs = meta.get("subagent_decisions") or []
    lines += ["## 三、子代理决策审计记录", ""]
    if sub_logs:
        lines += ["| 步骤 | 调用点 | 决策事项 | 结论与依据 |", "|-|-|-|-|"]
        for row in sub_logs:
            lines.append(f"| {row.get('step', '')} | {row.get('node', '')} | {row.get('topic', '')} | {row.get('conclusion', '')} |")
    else:
        lines.append("本轮无子代理软放宽或重测记录（或详见 `状态.md`）。")

    handoff = meta.get("handoff_notes") or [
        "移交下游 Agent System 评测：配置卡、冻结提示词、判分规则与回归题集",
        "移交开发工程验证：防重复写入、运行时熔断（最大轮次/单次 token/日预算）、高峰 1.5 倍压测",
    ]
    lines += ["", "## 四、移交清单与专业名词白话注释", ""]
    for h in handoff:
        lines.append(f"- {h}")
    lines += [
        "",
        "- **95% 区间（事件组）**：按独立事件重抽样得到的可靠波动范围，下界不破底线才算稳妥达标。",
        "- **实测单次成功费用**：总调用费用 ÷ 判分通过次数，已把失败、超时、重试、缓存和思考费用全算在内。",
        "- **TTFT / P50 / P95**：首字出来的时间 / 一半请求的耗时 / 最慢那 5% 请求的长尾耗时。",
    ]
    return "\n".join(lines) + "\n"


def render_html(stats_list, meta):
    title = meta.get("title") or "模型选型报告"
    date = meta.get("date") or ""
    nodes_meta = meta.get("nodes") or {}

    summary_rows = []
    node_sections = []
    for st in stats_list:
        nd = st["node"]
        nm = nodes_meta.get(nd) or {}
        daily = nm.get("daily_calls")
        primary = nm.get("primary") or "待拍板 3 选定"
        backup = nm.get("backup") or "待拍板 3 选定"
        prow = next((c for c in st["configs"] if c["config_id"] == primary), None)
        cps = fmt_cost(prow["cost_per_success"]) if prow else "—"
        rel = f"（{pct(prow['rel_to_ref'])}）" if (prow and prow.get("rel_to_ref") is not None) else ""
        monthly = f"{prow['cost_per_success'] * daily * 30:,.0f} 元" if (prow and prow.get("cost_per_success") is not None and daily) else "—"
        summary_rows.append(
            f"<tr><td><b>{escape(nd)}</b></td><td>{escape(primary)}</td><td>{escape(backup)}</td>"
            f"<td>{escape(cps + rel)}</td><td>{escape(monthly)}</td><td>{escape(nm.get('holdout', '待复核'))}</td>"
            f"<td>{escape(nm.get('risk_note', '—'))}</td></tr>"
        )

        trs = []
        for c in st["configs"]:
            ci = f"{pct(c['ci_low'])}~{pct(c['ci_high'])}" if c.get("ci_low") is not None else "—"
            ttft = f"{fmt_sec(c['ttft_p50_ms'])}/{fmt_sec(c['ttft_p95_ms'])}" if c.get("ttft_p50_ms") is not None else "—"
            lat = f"{fmt_sec(c['latency_p50_ms'])}/{fmt_sec(c['latency_p95_ms'])}"
            monthly_c = f"{c['cost_per_success'] * daily * 30:,.0f} 元" if (c.get("cost_per_success") is not None and daily) else "—"
            trs.append(
                f"<tr><td>{escape(c['config_id'])}</td><td>{c['questions']}/{c['groups']}</td>"
                f"<td><b>{pct(c['quality'])}</b> <span class='muted'>({ci})</span></td>"
                f"<td>{pct(c['full_repeat_pass'])} / {pct(c['cond_stability'])}</td>"
                f"<td>{ttft}</td><td>{lat}</td><td>{pct(c['error_rate'])}</td>"
                f"<td>{escape(fmt_cost(c['cost_per_success']))}</td><td>{pct(c.get('rel_to_ref'))}</td><td>{escape(monthly_c)}</td></tr>"
            )
        svg = build_scatter_svg(st, nm)
        node_sections.append(
            f"<section class='card'><h3>调用点：{escape(nd)} <span class='muted'>（参照：{escape(st.get('ref_config_id') or '未指定')}）</span></h3>"
            f"<div class='chart'>{svg}</div>"
            f"<div class='tbl'><table><thead><tr><th>配置</th><th>题/组</th><th>质量（95% 区间）</th><th>重复全过/条件稳定</th><th>TTFT (P50/P95)</th><th>耗时 (P50/P95)</th><th>报错率</th><th>实测单次成功费</th><th>相对参照</th><th>预计月费</th></tr></thead>"
            f"<tbody>{''.join(trs)}</tbody></table></div></section>"
        )

    sub_logs = meta.get("subagent_decisions") or []
    sub_html = (
        "<div class='tbl'><table><thead><tr><th>步骤</th><th>调用点</th><th>决策事项</th><th>结论与依据</th></tr></thead><tbody>"
        + "".join(
            f"<tr><td>{escape(r.get('step', ''))}</td><td>{escape(r.get('node', ''))}</td>"
            f"<td>{escape(r.get('topic', ''))}</td><td>{escape(r.get('conclusion', ''))}</td></tr>"
            for r in sub_logs
        )
        + "</tbody></table></div>"
    ) if sub_logs else "<p class='muted'>本轮无子代理软放宽或重测记录（详见状态文件）。</p>"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>
:root{{--bg:#F4F6F8;--card:#FFF;--ink:#17212B;--muted:#5B6876;--rule:#D4DCE3;--pri:#1F4FC4;--ref:#C2410C;--base:#0F766E;--f:"PingFang SC","Noto Sans SC","Microsoft YaHei",sans-serif}}
@media(prefers-color-scheme:dark){{:root{{--bg:#11161C;--card:#1A222B;--ink:#E6EBF0;--muted:#9AA7B4;--rule:#2B3642;--pri:#7CA2FF;--ref:#FB923C;--base:#2DD4BF;color-scheme:dark}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font-family:var(--f);font-size:15px;line-height:1.65}}
.wrap{{max-width:1120px;margin:0 auto;padding:28px 16px 56px;display:grid;gap:24px}}
header{{display:grid;gap:6px}}h1{{margin:0;font-size:24px;font-weight:600}}h2{{margin:0 0 10px;font-size:18px;font-weight:600}}h3{{margin:0 0 12px;font-size:16px;font-weight:600}}
.muted{{color:var(--muted);font-size:13px}}.card{{background:var(--card);border:1px solid var(--rule);border-radius:10px;padding:18px 20px}}
.tbl{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;min-width:700px;font-size:13.5px}}
th,td{{text-align:left;vertical-align:top;padding:8px 12px 8px 0;border-bottom:1px solid var(--rule)}}th{{color:var(--muted);font-weight:500}}
.chart{{margin:8px 0 14px;overflow-x:auto}}svg.scatter{{width:100%;max-width:760px;height:auto;display:block}}
.grid{{stroke:var(--rule);stroke-width:1}}.axis{{stroke:var(--muted);stroke-width:1.3}}
.ax{{font-size:11.5px;fill:var(--muted)}}.ax-title{{font-size:12px;fill:var(--ink);font-weight:500}}
.ref-q{{stroke:var(--base);stroke-width:1.3;stroke-dasharray:4 4}}.ref-ql{{font-size:11.5px;fill:var(--base)}}
.ref-c{{stroke:var(--ref);stroke-width:1.3;stroke-dasharray:4 4}}.ref-cl{{font-size:11.5px;fill:var(--ref)}}
.errbar{{stroke:var(--muted);stroke-width:1.2}}.pt-cand{{fill:var(--pri)}}.pt-ref{{fill:var(--ref)}}.pt-base{{fill:var(--base)}}
.pt-lab{{font-size:12px;fill:var(--ink);font-weight:500}}
.gloss{{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}}
.gitem{{border:1px solid var(--rule);border-radius:8px;padding:10px 12px;font-size:13px}}
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>{escape(title)}</h1>
  <div class="muted">生成日期：{escape(date)} ｜ 结论状态：{escape(meta.get('status', '待拍板 3 确认'))} ｜ 数据与 Markdown 报告 100% 同源</div>
</header>

<section class="card">
  <h2>一、核心结论一览</h2>
  <div class="tbl"><table>
    <thead><tr><th>调用点</th><th>推荐主用</th><th>推荐备用</th><th>实测单次成功费（相对参照）</th><th>预计月费</th><th>封存题复核</th><th>风险与兜底</th></tr></thead>
    <tbody>{''.join(summary_rows)}</tbody>
  </table></div>
</section>

{''.join(node_sections)}

<section class="card">
  <h2>三、子代理决策审计记录</h2>
  {sub_html}
</section>

<section class="card">
  <h2>四、专业说法白话注释</h2>
  <div class="gloss">
    <div class="gitem"><b>95% 区间（按事件组）</b><div class="muted">按独立事件重抽样算出的稳定区间，下界不破底线才算稳妥达标。</div></div>
    <div class="gitem"><b>实测单次成功费用</b><div class="muted">总费用 ÷ 判分通过次数，已包含失败、超时、重试、缓存和思考费用。</div></div>
    <div class="gitem"><b>TTFT / P50 / P95</b><div class="muted">首字出现耗时 / 一半请求的耗时 / 最慢那 5% 请求的长尾耗时。</div></div>
    <div class="gitem"><b>参照模型 vs 现有基线</b><div class="muted">橙点为参照模型（价格上限兼质量标尺），绿点为项目在用基线，蓝点为候选。</div></div>
  </div>
</section>
</div>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stats", nargs="+", required=True, help="stats.py summarize --json 导出的 JSON（可多个调用点）")
    ap.add_argument("--meta", help="可选报告元数据 JSON（项目名、主备推荐、月量、子代理审计日志等）")
    ap.add_argument("--md", required=True, help="输出飞书版 Markdown 报告路径")
    ap.add_argument("--html", required=True, help="输出单文件汇报 HTML 路径")
    a = ap.parse_args()

    stats_list = [json.load(open(p, encoding="utf-8")) for p in a.stats]
    meta = json.load(open(a.meta, encoding="utf-8")) if a.meta else {}

    os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.html)), exist_ok=True)

    md_text = render_markdown(stats_list, meta)
    html_text = render_html(stats_list, meta)

    with open(a.md, "w", encoding="utf-8") as f:
        f.write(md_text)
    with open(a.html, "w", encoding="utf-8") as f:
        f.write(html_text)
    print(f"已生成双格式同源报告：{a.md} ({len(md_text.encode())}B) ＋ {a.html} ({len(html_text.encode())}B)")


if __name__ == "__main__":
    main()
