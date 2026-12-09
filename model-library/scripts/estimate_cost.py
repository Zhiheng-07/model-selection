#!/usr/bin/env python3
"""S3 资料初筛算费 CLI：读取 catalog.json 估算单次任务费用与 100%/150% 参照线判定（纯标准库）。"""
import argparse
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from pricing_engine import estimate_single_call


def _price_line_status(pct):
    if pct is None:
        return "-"
    if pct <= 100.0:
        return "≤100% 正常"
    if pct <= 150.0:
        return "100%–150% 价格临界"
    return ">150% 超预算线"


def estimate_catalog(catalog, args):
    id_filter = {x.strip() for x in args.ids.split(",") if x.strip()} if args.ids else None
    models = catalog.get("models") or []
    if id_filter:
        models = [m for m in models if m["id"] in id_filter]

    rows = []
    for m in models:
        rmode = (m.get("reasoning") or {}).get("mode", "hybrid")
        extra_warn = []
        if rmode == "reasoning_only":
            eff_thinking = "on"
            if args.reasoning_tokens == 0:
                extra_warn.append("该模型为仅思考模式（不可关闭），未传 reasoning_tokens，实际输出费用会高于当前估算")
        elif args.thinking == "auto":
            eff_thinking = "on" if args.reasoning_tokens > 0 else "off"
        else:
            eff_thinking = args.thinking

        req = {
            "input_tokens": args.input_tokens,
            "output_tokens": args.output_tokens,
            "reasoning_tokens": args.reasoning_tokens,
            "cache_hit_rate": args.cache_hit_rate,
            "cache_mode": args.cache_mode,
            "cache_write_tokens": args.cache_write_tokens,
            "cache_storage_hours": args.cache_storage_hours,
            "thinking": eff_thinking,
            "time_window": args.time_window,
            "service_tier": args.service_tier,
        }
        res = estimate_single_call(m["pricing"], req)
        warnings = list(res.get("warnings") or []) + extra_warn
        rows.append({
            "id": m["id"],
            "model": m["model"],
            "vendor": m["vendor"],
            "channel_name": (m.get("channel_meta") or {}).get("channel_name", m["channel_id"]),
            "hosting_mode": m["hosting_mode"],
            "tier_value": (m.get("tier") or {}).get("value", "-"),
            "status": res["status"],
            "reason": res.get("reason"),
            "currency": res["currency"],
            "total_cost": res["total_cost"],
            "matched_tiers": res["matched_tiers"],
            "effective_rates_per_1m": res["effective_rates_per_1m"],
            "breakdown": res["breakdown"],
            "warnings": warnings,
        })

    ref_cost = None
    if args.ref_id:
        for r in rows:
            if r["id"] == args.ref_id:
                ref_cost = r["total_cost"]
                break
        if ref_cost is None:
            # 若被 --ids 过滤掉，从全库重算参照模型费用
            for m in catalog.get("models") or []:
                if m["id"] == args.ref_id:
                    rmode = (m.get("reasoning") or {}).get("mode", "hybrid")
                    eff_t = "on" if (rmode == "reasoning_only" or args.thinking == "on" or (args.thinking == "auto" and args.reasoning_tokens > 0)) else "off"
                    ref_res = estimate_single_call(m["pricing"], {
                        "input_tokens": args.input_tokens,
                        "output_tokens": args.output_tokens,
                        "reasoning_tokens": args.reasoning_tokens,
                        "cache_hit_rate": args.cache_hit_rate,
                        "cache_mode": args.cache_mode,
                        "cache_write_tokens": args.cache_write_tokens,
                        "cache_storage_hours": args.cache_storage_hours,
                        "thinking": eff_t,
                        "time_window": args.time_window,
                        "service_tier": args.service_tier,
                    })
                    ref_cost = ref_res["total_cost"]
                    break

    for r in rows:
        if r["status"] == "ok" and ref_cost and ref_cost > 0:
            pct = round(r["total_cost"] / ref_cost * 100.0, 2)
            r["ref_pct"] = pct
            r["price_line_status"] = _price_line_status(pct)
        else:
            r["ref_pct"] = None
            r["price_line_status"] = "估算不完整" if r["status"] != "ok" else "-"

    rows.sort(key=lambda r: (0 if r["status"] == "ok" else 1, r["total_cost"] if r["total_cost"] is not None else float("inf"), r["id"]))
    return ref_cost, rows


def _render_markdown(rows, ref_id, ref_cost):
    lines = [
        f"| 模型 ID | 定位档 | 单次估算费 | 相对参照（{ref_id or '无'}） | 价格线判定 | 命中计价档 | 提示 |",
        "|-|-|-:|-:|-|-|-|",
    ]
    for r in rows:
        cost_str = f"{r['total_cost']:.6g} {r['currency']}" if r["status"] == "ok" else "估算不完整"
        pct_str = f"{r['ref_pct']:.1f}%" if r["ref_pct"] is not None else "-"
        tiers_str = " / ".join(r["matched_tiers"]) or "-"
        warn_str = "；".join(r["warnings"]) if r["warnings"] else "-"
        lines.append(f"| `{r['id']}` | {r['tier_value']} | {cost_str} | {pct_str} | {r['price_line_status']} | {tiers_str} | {warn_str} |")
    if ref_id and ref_cost is not None:
        lines.append(f"\n参照模型 `{ref_id}` 基准费用：{ref_cost:.6g}")
    return "\n".join(lines)


def _render_table(rows, ref_id, ref_cost):
    out = []
    if ref_id:
        ref_str = f"{ref_cost:.6g}" if ref_cost is not None else "无法估算"
        out.append(f"参照模型: {ref_id} (基准费用: {ref_str})")
    header = f"{'模型 ID':46} {'定位档':8} {'单次费用':14} {'相对参照':10} {'判定':16} {'命中档位'}"
    out.append(header)
    out.append("-" * len(header))
    for r in rows:
        cost_str = f"{r['total_cost']:.6g} {r['currency']}" if r["status"] == "ok" else "估算不完整"
        pct_str = f"{r['ref_pct']:.1f}%" if r["ref_pct"] is not None else "-"
        tiers_str = " / ".join(r["matched_tiers"]) or "-"
        out.append(f"{r['id']:46} {r['tier_value']:8} {cost_str:14} {pct_str:10} {r['price_line_status']:16} {tiers_str}")
        if r["warnings"]:
            out.append(f"  [!] {'；'.join(r['warnings'])}")
    return "\n".join(out)


def main():
    default_catalog = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "catalog.json"))
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog", default=default_catalog, help="catalog.json 路径")
    ap.add_argument("--input-tokens", type=int, required=True, help="典型输入 token 数")
    ap.add_argument("--output-tokens", type=int, required=True, help="典型输出 token 数（不含思考）")
    ap.add_argument("--reasoning-tokens", type=int, default=0, help="预估思考 token 数")
    ap.add_argument("--cache-hit-rate", type=float, default=0.0, help="缓存命中率 [0, 1]")
    ap.add_argument("--cache-mode", choices=["implicit", "explicit", "none"], default="implicit")
    ap.add_argument("--cache-write-tokens", type=int, default=0)
    ap.add_argument("--cache-storage-hours", type=float, default=0.0)
    ap.add_argument("--thinking", choices=["auto", "on", "off"], default="auto")
    ap.add_argument("--time-window", choices=["all", "peak", "offpeak"], default="all")
    ap.add_argument("--service-tier", choices=["standard", "batch", "flex_low_priority"], default="standard")
    ap.add_argument("--ref-id", help="参照模型 ID（100%/150% 参照线基准）")
    ap.add_argument("--ids", help="仅过滤指定逗号分隔的模型 ID")
    ap.add_argument("--format", choices=["table", "markdown", "json"], default="table")
    args = ap.parse_args()

    with open(args.catalog, "r", encoding="utf-8") as f:
        catalog = json.load(f)

    ref_cost, rows = estimate_catalog(catalog, args)
    if args.format == "json":
        payload = {
            "request": {
                "input_tokens": args.input_tokens,
                "output_tokens": args.output_tokens,
                "reasoning_tokens": args.reasoning_tokens,
                "cache_hit_rate": args.cache_hit_rate,
                "cache_mode": args.cache_mode,
                "thinking": args.thinking,
                "time_window": args.time_window,
                "service_tier": args.service_tier,
            },
            "ref_id": args.ref_id,
            "ref_cost": ref_cost,
            "results": rows,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    elif args.format == "markdown":
        print(_render_markdown(rows, args.ref_id, ref_cost))
    else:
        print(_render_table(rows, args.ref_id, ref_cost))


if __name__ == "__main__":
    main()
