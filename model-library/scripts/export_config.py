#!/usr/bin/env python3
"""S4 接口排雷导出器：读取 catalog.json，按指定思考档位与典型用量折算 4 标量单价并导出 configs.jsonl 行（纯标准库）。"""
import argparse
import datetime
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from pricing_engine import estimate_single_call


def build_config_record(model_entry, args):
    reasoning_cfg = model_entry.get("reasoning") or {}
    levels = reasoning_cfg.get("levels") or {}
    rmode = reasoning_cfg.get("mode", "hybrid")

    thinking_level = args.thinking or reasoning_cfg.get("default_level", "off")
    if levels and thinking_level not in levels:
        raise ValueError(f"{model_entry['id']} 不支持思考档位 {thinking_level!r}（可选: {list(levels.keys())}）")
    if rmode == "reasoning_only" and thinking_level == "off":
        raise ValueError(f"{model_entry['id']} 为仅思考模式，不支持 --thinking off")

    lvl_obj = levels.get(thinking_level, {})
    req_thinking = "off" if (thinking_level == "off" and rmode != "reasoning_only") else "on"
    reas_tokens = args.reasoning_tokens if args.reasoning_tokens is not None else (0 if req_thinking == "off" else 2000)

    res = estimate_single_call(model_entry["pricing"], {
        "input_tokens": args.input_tokens,
        "output_tokens": args.output_tokens,
        "reasoning_tokens": reas_tokens,
        "cache_hit_rate": 0.0,
        "cache_mode": args.cache_mode,
        "thinking": req_thinking,
        "time_window": args.time_window,
        "service_tier": args.service_tier,
    })
    if res["status"] != "ok":
        raise ValueError(f"{model_entry['id']} 计价信息不完整，无法折算 4 标量单价（reason={res.get('reason')}）")

    if args.temperature is not None:
        temp = args.temperature
    elif lvl_obj.get("temperature_supported"):
        temp = lvl_obj.get("temperature_default")
    else:
        temp = None

    spec_max_out = (model_entry.get("specs") or {}).get("max_output_tokens") or 4096
    max_out = args.max_output_tokens if args.max_output_tokens is not None else min(4096, spec_max_out)
    rates = res["effective_rates_per_1m"]
    cmeta = model_entry["channel_meta"]

    return {
        "config_id": args.config_id,
        "role": args.role,
        "model": model_entry["effective_call_model"],
        "version_snapshot": model_entry.get("version_snapshot"),
        "channel": cmeta["channel_name"],
        "channel_id": model_entry["channel_id"],
        "base_url": model_entry["effective_base_url"],
        "api_key_env": cmeta["api_key_env"],
        "region": cmeta["region"],
        "library_entry": model_entry["id"],
        "inference_provider": model_entry["inference_provider"],
        "hosting_mode": model_entry["hosting_mode"],
        "reasoning": thinking_level,
        "extra_body": lvl_obj.get("extra_body"),
        "temperature": temp,
        "max_output_tokens": max_out,
        "pricing_per_1m": {
            "input": rates["input"],
            "cache_hit": rates["cache_hit"],
            "output": rates["output"],
            "reasoning": rates["reasoning"],
            "currency": res["currency"],
        },
        "pricing_tier_basis": {
            "matched_tiers": res["matched_tiers"],
            "input_tokens": args.input_tokens,
            "output_tokens": args.output_tokens,
            "reasoning_tokens": reas_tokens,
            "thinking": thinking_level,
            "time_window": args.time_window,
            "service_tier": args.service_tier,
        },
        "prompt_versions": {},
        "parse_rule": "",
        "retry_rule": "服务端 5xx 重试 1 次，费用计入原题",
        "timeout_ms": 60000,
        "judge": None,
        "created_at": datetime.date.today().isoformat(),
        "frozen": False,
    }, res.get("warnings") or []


def main():
    default_catalog = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "catalog.json"))
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--catalog", default=default_catalog, help="catalog.json 路径")
    ap.add_argument("--id", required=True, help="候选库模型 ID，如 deepseek-v4-pro@deepseek-official")
    ap.add_argument("--config-id", required=True, help="导出配置 ID，如 C01-v1")
    ap.add_argument("--role", choices=["reference", "baseline", "candidate"], default="candidate")
    ap.add_argument("--thinking", help="思考档位（默认取模型 reasoning.default_level）")
    ap.add_argument("--input-tokens", type=int, default=8000)
    ap.add_argument("--output-tokens", type=int, default=1000)
    ap.add_argument("--reasoning-tokens", type=int, default=None)
    ap.add_argument("--cache-mode", choices=["implicit", "explicit", "none"], default="implicit")
    ap.add_argument("--time-window", choices=["all", "peak", "offpeak"], default="all")
    ap.add_argument("--service-tier", choices=["standard", "batch", "flex_low_priority"], default="standard")
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--max-output-tokens", type=int, default=None)
    ap.add_argument("--out", help="追加写入目标 JSONL 文件路径（省略则打印到 stdout）")
    ap.add_argument("--card-note", action="store_true", help="将配置卡折算依据注释输出到 stderr")
    args = ap.parse_args()

    with open(args.catalog, "r", encoding="utf-8") as f:
        catalog = json.load(f)

    entry = next((m for m in catalog.get("models") or [] if m["id"] == args.id), None)
    if entry is None:
        sys.exit(f"在 {args.catalog} 中找不到模型 {args.id}")

    try:
        record, warnings = build_config_record(entry, args)
    except ValueError as e:
        sys.exit(str(e))

    line = json.dumps(record, ensure_ascii=False)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(f"已导出 {args.config_id} ({args.id}) → {args.out}")
    else:
        print(line)

    if args.card_note or warnings:
        basis = record["pricing_tier_basis"]
        p = record["pricing_per_1m"]
        print(
            f"[折算说明] {args.config_id}: 依据档位 {basis['matched_tiers']} "
            f"(in={basis['input_tokens']}, out={basis['output_tokens']}, reas={basis['reasoning_tokens']}, "
            f"thinking={basis['thinking']}, window={basis['time_window']}, tier={basis['service_tier']}) "
            f"→ 单价(元/1M): input={p['input']}, cache_hit={p['cache_hit']}, output={p['output']}, reasoning={p['reasoning']}",
            file=sys.stderr,
        )
        for w in warnings:
            print(f"[WARN] {w}", file=sys.stderr)


if __name__ == "__main__":
    main()
