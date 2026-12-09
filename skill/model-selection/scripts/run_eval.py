#!/usr/bin/env python3
"""极简 OpenAI 兼容评测运行器（纯标准库，Python 3.8+）。

适用国内主流兼容 OpenAI Chat Completions 协议的渠道（DeepSeek、阿里云百炼、火山方舟、智谱等），
直接按 references/记录格式.md 输出标准 runs-*.jsonl。
支持：
  - 工作流单轮题（task_kind="workflow"，默认）
  - 智能体轻量模拟工具题（task_kind="agent"，按 mock_tools 查表返回，受 max_turns 限制）
  - 可选 --stream 实测首字延迟（ttft_ms）
  - API key 仅从环境变量读取（cfg["api_key_env"]），绝不落盘

用法：
  python3 scripts/run_eval.py \
    --configs 配置/configs.jsonl --config C01-v1 \
    --samples 04-题库/题目/考试.jsonl \
    --out 05-运行记录/runs-C01-v1.jsonl \
    --repeat 3 [--stage 初测] [--stream] [--dry-run]
"""
import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request


def read_jsonl(paths):
    rows = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                rows.append(json.loads(line))
    return rows


def iso_now():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def compute_cost(tokens, pricing):
    if not pricing:
        return 0.0
    inp_total = tokens.get("input", 0) or 0
    hit = tokens.get("cache_hit", 0) or 0
    miss = max(0, inp_total - hit)
    out = tokens.get("output", 0) or 0
    reas = tokens.get("reasoning", 0) or 0
    p_in = float(pricing.get("input", 0.0) or 0.0)
    p_hit = float(pricing.get("cache_hit", p_in) or p_in)
    p_out = float(pricing.get("output", 0.0) or 0.0)
    p_reas = float(pricing.get("reasoning", p_out) or p_out)
    return (miss * p_in + hit * p_hit + out * p_out + reas * p_reas) / 1_000_000.0


def extract_usage(usage_obj):
    if not isinstance(usage_obj, dict):
        return {"input": 0, "cache_hit": 0, "output": 0, "reasoning": 0}
    inp = usage_obj.get("prompt_tokens") or usage_obj.get("input_tokens") or 0
    out = usage_obj.get("completion_tokens") or usage_obj.get("output_tokens") or 0
    hit = usage_obj.get("prompt_cache_hit_tokens") or 0
    pdet = usage_obj.get("prompt_tokens_details") or {}
    if not hit and isinstance(pdet, dict):
        hit = pdet.get("cached_tokens") or 0
    cdet = usage_obj.get("completion_tokens_details") or {}
    reas = cdet.get("reasoning_tokens") or 0 if isinstance(cdet, dict) else 0
    # 注意：多数 OpenAI 兼容接口 completion_tokens 已含 reasoning_tokens，若含则避免重复计费
    net_out = max(0, out - reas) if out >= reas else out
    return {"input": int(inp), "cache_hit": int(hit), "output": int(net_out), "reasoning": int(reas)}


def call_openai(cfg, api_key, messages, tools=None, response_format=None, stream=False):
    base = cfg["base_url"].rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    body = {
        "model": cfg.get("version_snapshot") or cfg["model"],
        "messages": messages,
    }
    if cfg.get("temperature") is not None:
        body["temperature"] = cfg["temperature"]
    if cfg.get("max_output_tokens") is not None:
        body["max_tokens"] = cfg["max_output_tokens"]
    if tools:
        body["tools"] = tools
    if response_format:
        body["response_format"] = response_format
    if cfg.get("extra_body") and isinstance(cfg["extra_body"], dict):
        body.update(cfg["extra_body"])
    if stream:
        body["stream"] = True
        body["stream_options"] = {"include_usage": True}

    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    timeout_s = (cfg.get("timeout_ms") or 60000) / 1000.0
    t0 = time.monotonic()
    ttft_ms = None

    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if not stream:
                data = json.loads(resp.read().decode("utf-8"))
                lat_ms = int((time.monotonic() - t0) * 1000)
                choice = (data.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                raw_tcs = msg.get("tool_calls") or []
                tcs = []
                for tc in raw_tcs:
                    fn = tc.get("function") or {}
                    tcs.append({
                        "id": tc.get("id", ""),
                        "name": fn.get("name", ""),
                        "arguments": fn.get("arguments", "{}"),
                    })
                return {
                    "status": "ok",
                    "error_type": None,
                    "error_message": None,
                    "latency_ms": lat_ms,
                    "ttft_ms": None,
                    "content": msg.get("content") or "",
                    "tool_calls": tcs,
                    "stop_reason": choice.get("finish_reason") or "stop",
                    "tokens": extract_usage(data.get("usage")),
                }
            # 流式解析 SSE，记录首字延迟
            chunks = []
            tc_map = {}
            usage_obj = None
            finish_reason = "stop"
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    ev = json.loads(payload)
                except Exception:
                    continue
                if ev.get("usage"):
                    usage_obj = ev["usage"]
                choices = ev.get("choices") or []
                if not choices:
                    continue
                c0 = choices[0]
                if c0.get("finish_reason"):
                    finish_reason = c0["finish_reason"]
                delta = c0.get("delta") or {}
                if delta.get("content"):
                    if ttft_ms is None:
                        ttft_ms = int((time.monotonic() - t0) * 1000)
                    chunks.append(delta["content"])
                for dtc in delta.get("tool_calls") or []:
                    if ttft_ms is None:
                        ttft_ms = int((time.monotonic() - t0) * 1000)
                    idx = dtc.get("index", 0)
                    slot = tc_map.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if dtc.get("id"):
                        slot["id"] = dtc["id"]
                    fn = dtc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
            lat_ms = int((time.monotonic() - t0) * 1000)
            tcs = [tc_map[k] for k in sorted(tc_map)]
            return {
                "status": "ok",
                "error_type": None,
                "error_message": None,
                "latency_ms": lat_ms,
                "ttft_ms": ttft_ms,
                "content": "".join(chunks),
                "tool_calls": tcs,
                "stop_reason": finish_reason,
                "tokens": extract_usage(usage_obj),
            }
    except urllib.error.HTTPError as e:
        lat_ms = int((time.monotonic() - t0) * 1000)
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        # 401/403/404/400 归我方接入配置错；429/5xx 归服务端错
        etype = "access" if e.code in (400, 401, 403, 404) else "service"
        return {
            "status": "error",
            "error_type": etype,
            "error_message": f"HTTP {e.code}: {err_body}",
            "latency_ms": lat_ms,
            "ttft_ms": ttft_ms,
            "content": "",
            "tool_calls": [],
            "stop_reason": "error",
            "tokens": {"input": 0, "cache_hit": 0, "output": 0, "reasoning": 0},
        }
    except TimeoutError as e:
        return {
            "status": "timeout",
            "error_type": "service",
            "error_message": f"Timeout: {e}",
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "ttft_ms": ttft_ms,
            "content": "",
            "tool_calls": [],
            "stop_reason": "error",
            "tokens": {"input": 0, "cache_hit": 0, "output": 0, "reasoning": 0},
        }
    except Exception as e:
        return {
            "status": "error",
            "error_type": "service",
            "error_message": f"{type(e).__name__}: {e}",
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "ttft_ms": ttft_ms,
            "content": "",
            "tool_calls": [],
            "stop_reason": "error",
            "tokens": {"input": 0, "cache_hit": 0, "output": 0, "reasoning": 0},
        }


def resolve_mock_tool(mock_tools, name, args_raw):
    spec = (mock_tools or {}).get(name)
    if spec is None:
        return {"error": f"UNKNOWN_TOOL: {name}"}
    if isinstance(spec, dict) and "error" in spec:
        return {"error": spec["error"]}
    if isinstance(spec, dict) and "cases" in spec:
        try:
            args = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
        except Exception:
            args = {}
        for case in spec["cases"]:
            match = case.get("when") or {}
            if all(args.get(k) == v for k, v in match.items()):
                return case.get("return")
    if isinstance(spec, dict) and "default" in spec:
        return spec["default"]
    return spec


def run_sample(cfg, api_key, sample, attempt, run_id, stream=False, dry_run=False):
    started = iso_now()
    inp = sample["input"]
    msgs = []
    if inp.get("system"):
        msgs.append({"role": "system", "content": inp["system"]})
    msgs.extend(inp.get("messages") or [])
    tools = inp.get("tools") or None
    rf = inp.get("response_format") or None
    task_kind = sample.get("task_kind") or "workflow"

    if dry_run:
        return {
            "run_id": run_id,
            "sample_id": sample["sample_id"],
            "config_id": cfg["config_id"],
            "node": sample.get("node") or "通用",
            "attempt": attempt,
            "status": "ok",
            "error_type": None,
            "error_message": None,
            "started_at": started,
            "ended_at": iso_now(),
            "latency_ms": 100,
            "ttft_ms": 40 if stream else None,
            "tokens": {"input": 100, "cache_hit": 0, "output": 20, "reasoning": 0},
            "cost": compute_cost({"input": 100, "cache_hit": 0, "output": 20, "reasoning": 0}, cfg.get("pricing_per_1m")),
            "currency": (cfg.get("pricing_per_1m") or {}).get("currency", "CNY"),
            "raw_output": "[DRY_RUN]",
            "tool_calls": [],
            "parsed": None,
            "turns": [] if task_kind == "agent" else None,
            "stop_reason": "stop",
        }

    if task_kind != "agent":
        res = call_openai(cfg, api_key, msgs, tools=tools, response_format=rf, stream=stream)
        cost = compute_cost(res["tokens"], cfg.get("pricing_per_1m"))
        return {
            "run_id": run_id,
            "sample_id": sample["sample_id"],
            "config_id": cfg["config_id"],
            "node": sample.get("node") or "通用",
            "attempt": attempt,
            "status": res["status"],
            "error_type": res["error_type"],
            "error_message": res["error_message"],
            "started_at": started,
            "ended_at": iso_now(),
            "latency_ms": res["latency_ms"],
            "ttft_ms": res["ttft_ms"],
            "tokens": res["tokens"],
            "cost": round(cost, 8),
            "currency": (cfg.get("pricing_per_1m") or {}).get("currency", "CNY"),
            "raw_output": res["content"],
            "tool_calls": res["tool_calls"],
            "parsed": None,
            "turns": None,
            "stop_reason": res["stop_reason"],
        }

    # 智能体轻量多轮循环（确定性模拟工具 + 最大轮次上限）
    max_turns = int(sample.get("max_turns") or 6)
    mock_tools = sample.get("mock_tools") or {}
    turns_log = []
    tot_tokens = {"input": 0, "cache_hit": 0, "output": 0, "reasoning": 0}
    tot_lat = 0
    first_ttft = None
    last_res = None
    stop_reason = "max_turns"

    for t in range(1, max_turns + 1):
        res = call_openai(cfg, api_key, msgs, tools=tools, response_format=rf, stream=stream)
        last_res = res
        tot_lat += res["latency_ms"]
        if first_ttft is None and res["ttft_ms"] is not None:
            first_ttft = res["ttft_ms"]
        for k in tot_tokens:
            tot_tokens[k] += res["tokens"].get(k, 0)
        if res["status"] != "ok":
            stop_reason = "error"
            break
        tcs = res["tool_calls"]
        if not tcs:
            turns_log.append({"turn": t, "tool_calls": [], "tool_results": [], "assistant_text": res["content"]})
            stop_reason = res["stop_reason"] or "stop"
            break
        # 追加 assistant 工具调用消息 + 确定性模拟工具返回
        msgs.append({
            "role": "assistant",
            "content": res["content"] or "",
            "tool_calls": [
                {"id": tc["id"] or f"call_{t}_{i}", "type": "function",
                 "function": {"name": tc["name"], "arguments": tc["arguments"] if isinstance(tc["arguments"], str) else json.dumps(tc["arguments"], ensure_ascii=False)}}
                for i, tc in enumerate(tcs)
            ],
        })
        t_results = []
        for i, tc in enumerate(tcs):
            cid = tc["id"] or f"call_{t}_{i}"
            ret = resolve_mock_tool(mock_tools, tc["name"], tc["arguments"])
            ret_str = json.dumps(ret, ensure_ascii=False)
            t_results.append({"tool": tc["name"], "return": ret})
            msgs.append({"role": "tool", "tool_call_id": cid, "content": ret_str})
        turns_log.append({"turn": t, "tool_calls": tcs, "tool_results": t_results, "assistant_text": res["content"]})

    cost = compute_cost(tot_tokens, cfg.get("pricing_per_1m"))
    return {
        "run_id": run_id,
        "sample_id": sample["sample_id"],
        "config_id": cfg["config_id"],
        "node": sample.get("node") or "通用",
        "attempt": attempt,
        "status": last_res["status"] if last_res else "error",
        "error_type": last_res["error_type"] if last_res else "program",
        "error_message": last_res["error_message"] if last_res else "未执行任何轮次",
        "started_at": started,
        "ended_at": iso_now(),
        "latency_ms": tot_lat,
        "ttft_ms": first_ttft,
        "tokens": tot_tokens,
        "cost": round(cost, 8),
        "currency": (cfg.get("pricing_per_1m") or {}).get("currency", "CNY"),
        "raw_output": last_res["content"] if last_res else "",
        "tool_calls": last_res["tool_calls"] if last_res else [],
        "parsed": None,
        "turns": turns_log,
        "stop_reason": stop_reason,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--configs", required=True, help="配置 JSONL（如 配置/configs.jsonl）")
    ap.add_argument("--config", required=True, help="要运行的 config_id")
    ap.add_argument("--samples", nargs="+", required=True, help="题目 JSONL（可多个）")
    ap.add_argument("--out", required=True, help="输出运行记录 JSONL 路径（追加写入）")
    ap.add_argument("--repeat", type=int, default=1, help="每题重复次数（默认 1；正式开考 3 或 5）")
    ap.add_argument("--stage", help="仅运行指定 stage（如 初测 / 加测）")
    ap.add_argument("--limit", type=int, help="最多运行前 N 道题（试跑或探针用）")
    ap.add_argument("--stream", action="store_true", help="启用流式模式以记录 ttft_ms")
    ap.add_argument("--dry-run", action="store_true", help="离线演练，不实际调用接口")
    a = ap.parse_args()

    cfgs = {c["config_id"]: c for c in read_jsonl([a.configs])}
    if a.config not in cfgs:
        sys.exit(f"在 {a.configs} 中找不到配置 {a.config}")
    cfg = cfgs[a.config]

    api_key = ""
    if not a.dry_run:
        env_name = cfg.get("api_key_env")
        if not env_name:
            sys.exit(f"配置 {a.config} 缺少 api_key_env 字段（只写环境变量名，不写明文 key）")
        api_key = os.environ.get(env_name, "")
        if not api_key:
            sys.exit(f"环境变量 {env_name} 未设置")

    samples = read_jsonl(a.samples)
    if a.stage:
        samples = [s for s in samples if s.get("stage") == a.stage]
    if a.limit:
        samples = samples[:a.limit]

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    ts_tag = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    seq = 0
    with open(a.out, "a", encoding="utf-8") as fout:
        for att in range(1, a.repeat + 1):
            for s in samples:
                seq += 1
                rid = f"R-{ts_tag}-{a.config}-{seq:05d}"
                rec = run_sample(cfg, api_key, s, att, rid, stream=a.stream, dry_run=a.dry_run)
                fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fout.flush()
    print(f"完成：{cfg['config_id']} 跑了 {len(samples)} 题 × {a.repeat} 次 = {seq} 条运行记录 → {a.out}")


if __name__ == "__main__":
    main()
