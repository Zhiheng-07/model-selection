#!/usr/bin/env python3
"""纯 Python 3.8+ 标准库多维条件算费引擎（Phase 0 / S3 / S4 共用核心）。

支持：
  - 左闭右开区间 [min, max)（max=None 表示无上限）
  - tier_basis: "input_tokens"（按输入长度分档）或 "total_tokens"（按输入+输出+思考总长分档）
  - billing_rule:
      * "whole_request": 命中档位后整单按该档单价计费
      * "marginal": 按 [min, max) 分段超额累进计费
          - tier_basis=="input_tokens" 时，输入 token（含命中/未命中按 cache_hit_rate 等比分配）
            按分段累进，输出与思考 token 按最后触及档位的 output/reasoning 单价计费；
          - tier_basis=="total_tokens" 时，依次将输入 [0, in)、输出 [in, in+out)、
            思考 [in+out, in+out+reas) 切分到对应区间按各段单价累进。
  - when 多维条件：input_tokens / output_tokens / thinking / time_window / service_tier
"""


def _in_range(val, pair):
    lo, hi = pair
    if val < lo:
        return False
    if hi is not None and val >= hi:
        return False
    return True


def _resolve_cache_hit_price(tier, cache_mode, has_cache_hit, warnings):
    if cache_mode == "none":
        return tier["input"]
    if cache_mode == "explicit":
        if tier.get("cache_hit_explicit") is not None:
            return tier["cache_hit_explicit"]
        if tier.get("cache_hit_implicit") is not None:
            if has_cache_hit:
                warnings.append("显式缓存命中价缺失，已回退为隐式缓存命中价")
            return tier["cache_hit_implicit"]
        if has_cache_hit:
            warnings.append("缓存命中价缺失，已回退为普通输入价")
        return tier["input"]
    # implicit
    if tier.get("cache_hit_implicit") is not None:
        return tier["cache_hit_implicit"]
    if has_cache_hit:
        warnings.append("隐式缓存命中价缺失，已回退为普通输入价")
    return tier["input"]


def _resolve_reasoning_price(tier, reasoning_tokens, warnings):
    if tier.get("reasoning") is not None:
        return tier["reasoning"]
    if reasoning_tokens > 0:
        warnings.append("未单列思考单价，按输出单价计费")
    return tier["output"]


def _filter_non_bracket_tiers(tiers, req_thinking, req_time_window, req_service_tier, warnings):
    matched = []
    for t in tiers:
        w = t["when"]
        if w["service_tier"] != req_service_tier:
            continue
        if w["thinking"] not in ("any", req_thinking):
            continue
        matched.append(t)

    exact_tw = [t for t in matched if t["when"]["time_window"] in ("all", req_time_window)]
    if exact_tw:
        return exact_tw

    if req_time_window == "all":
        peak_tw = [t for t in matched if t["when"]["time_window"] == "peak"]
        if peak_tw:
            warnings.append("未指定时段，峰谷分时模型按高峰时段（peak）保守估算")
            return peak_tw
    return []


def estimate_single_call(pricing, req):
    currency = pricing.get("currency", "CNY")
    input_tokens = max(0, int(req.get("input_tokens", 0) or 0))
    output_tokens = max(0, int(req.get("output_tokens", 0) or 0))
    reasoning_tokens = max(0, int(req.get("reasoning_tokens", 0) or 0))
    cache_hit_rate = float(req.get("cache_hit_rate", 0.0) or 0.0)
    cache_hit_rate = min(1.0, max(0.0, cache_hit_rate))
    cache_mode = req.get("cache_mode", "implicit")
    cache_write_tokens = max(0, int(req.get("cache_write_tokens", 0) or 0))
    req_thinking = req.get("thinking") or ("on" if reasoning_tokens > 0 else "off")
    req_time_window = req.get("time_window", "all")
    req_service_tier = req.get("service_tier", "standard")
    cache_storage_hours = float(req.get("cache_storage_hours", 0.0) or 0.0)

    warnings = []
    if pricing.get("multimodal_billing_note") and not req.get("multimodal_included", False):
        warnings.append("未传入图片/视频换算量，多模态附加费用未计入")

    tier_basis = pricing.get("tier_basis", "input_tokens")
    billing_rule = pricing.get("billing_rule", "whole_request")
    tiers = pricing.get("tiers") or []

    candidates = _filter_non_bracket_tiers(
        tiers, req_thinking, req_time_window, req_service_tier, warnings
    )
    if not candidates:
        return {
            "status": "incomplete",
            "reason": "no_matching_tier_for_conditions",
            "currency": currency,
            "total_cost": None,
            "matched_tiers": [],
            "effective_rates_per_1m": None,
            "breakdown": None,
            "warnings": warnings,
        }

    billable_out = output_tokens + reasoning_tokens
    basis_tokens = input_tokens if tier_basis == "input_tokens" else (input_tokens + billable_out)

    if billing_rule == "whole_request":
        hit_tier = None
        for t in candidates:
            w = t["when"]
            if _in_range(basis_tokens, w["input_tokens"]) and _in_range(billable_out, w["output_tokens"]):
                hit_tier = t
                break
        if hit_tier is None:
            return {
                "status": "incomplete",
                "reason": "no_matching_token_range",
                "currency": currency,
                "total_cost": None,
                "matched_tiers": [],
                "effective_rates_per_1m": None,
                "breakdown": None,
                "warnings": warnings,
            }
        if hit_tier.get("input") is None or hit_tier.get("output") is None:
            return {
                "status": "incomplete",
                "reason": "missing_input_or_output_price",
                "currency": currency,
                "total_cost": None,
                "matched_tiers": [hit_tier["label"]],
                "effective_rates_per_1m": None,
                "breakdown": None,
                "warnings": warnings,
            }

        hit_tokens = input_tokens * cache_hit_rate
        miss_tokens = max(0.0, input_tokens - hit_tokens)
        p_in = float(hit_tier["input"])
        p_hit = float(_resolve_cache_hit_price(hit_tier, cache_mode, hit_tokens > 0, warnings))
        p_out = float(hit_tier["output"])
        p_reas = float(_resolve_reasoning_price(hit_tier, reasoning_tokens, warnings))
        p_write = float(hit_tier["cache_write_explicit"]) if hit_tier.get("cache_write_explicit") is not None else p_in

        storage_cost = 0.0
        if hit_tier.get("cache_storage_per_hour") is not None:
            if cache_storage_hours > 0 and hit_tokens > 0:
                storage_cost = hit_tokens * float(hit_tier["cache_storage_per_hour"]) * cache_storage_hours / 1_000_000.0
            else:
                warnings.append("支持显式缓存按小时存储费，当前未计入存储时长费")

        c_miss = miss_tokens * p_in / 1_000_000.0
        c_hit = hit_tokens * p_hit / 1_000_000.0
        c_write = cache_write_tokens * p_write / 1_000_000.0
        c_out = output_tokens * p_out / 1_000_000.0
        c_reas = reasoning_tokens * p_reas / 1_000_000.0
        total = round(c_miss + c_hit + c_write + c_out + c_reas + storage_cost, 8)

        return {
            "status": "ok",
            "currency": currency,
            "total_cost": total,
            "matched_tiers": [hit_tier["label"]],
            "effective_rates_per_1m": {
                "input": p_in,
                "cache_hit": p_hit,
                "output": p_out,
                "reasoning": p_reas,
            },
            "breakdown": {
                "input_miss_tokens": miss_tokens,
                "input_miss_cost": round(c_miss, 8),
                "input_hit_tokens": hit_tokens,
                "input_hit_cost": round(c_hit, 8),
                "cache_write_tokens": cache_write_tokens,
                "cache_write_cost": round(c_write, 8),
                "output_tokens": output_tokens,
                "output_cost": round(c_out, 8),
                "reasoning_tokens": reasoning_tokens,
                "reasoning_cost": round(c_reas, 8),
                "storage_cost": round(storage_cost, 8),
            },
            "warnings": warnings,
        }

    # billing_rule == "marginal"
    out_filtered = [t for t in candidates if _in_range(billable_out, t["when"]["output_tokens"])]
    out_filtered.sort(key=lambda t: t["when"]["input_tokens"][0])
    if not out_filtered:
        return {
            "status": "incomplete",
            "reason": "no_matching_marginal_tiers",
            "currency": currency,
            "total_cost": None,
            "matched_tiers": [],
            "effective_rates_per_1m": None,
            "breakdown": None,
            "warnings": warnings,
        }

    def _slice_span(start_pos, end_pos):
        slices = []
        cursor = start_pos
        for t in out_filtered:
            lo, hi = t["when"]["input_tokens"]
            hi_eff = float("inf") if hi is None else hi
            if end_pos <= lo or cursor >= hi_eff:
                continue
            seg_lo = max(cursor, lo)
            seg_hi = min(end_pos, hi_eff)
            if seg_hi > seg_lo:
                slices.append((t, seg_hi - seg_lo))
                cursor = seg_hi
            if cursor >= end_pos:
                break
        if cursor < end_pos:
            return None
        return slices

    in_slices = _slice_span(0, input_tokens) if input_tokens > 0 else [(out_filtered[0], 0)]
    if in_slices is None:
        return {
            "status": "incomplete",
            "reason": "marginal_input_gap",
            "currency": currency,
            "total_cost": None,
            "matched_tiers": [],
            "effective_rates_per_1m": None,
            "breakdown": None,
            "warnings": warnings,
        }

    matched_labels = []
    c_miss = 0.0
    c_hit = 0.0
    total_hit = 0.0
    total_miss = 0.0
    for t, span in in_slices:
        if t.get("input") is None or t.get("output") is None:
            return {
                "status": "incomplete",
                "reason": "missing_input_or_output_price",
                "currency": currency,
                "total_cost": None,
                "matched_tiers": [t["label"]],
                "effective_rates_per_1m": None,
                "breakdown": None,
                "warnings": warnings,
            }
        if t["label"] not in matched_labels:
            matched_labels.append(t["label"])
        s_hit = span * cache_hit_rate
        s_miss = span - s_hit
        p_in = float(t["input"])
        p_hit = float(_resolve_cache_hit_price(t, cache_mode, s_hit > 0, warnings))
        c_miss += s_miss * p_in / 1_000_000.0
        c_hit += s_hit * p_hit / 1_000_000.0
        total_hit += s_hit
        total_miss += s_miss

    if tier_basis == "input_tokens":
        last_t = in_slices[-1][0]
        p_out = float(last_t["output"])
        p_reas = float(_resolve_reasoning_price(last_t, reasoning_tokens, warnings))
        c_out = output_tokens * p_out / 1_000_000.0
        c_reas = reasoning_tokens * p_reas / 1_000_000.0
    else:
        out_slices = _slice_span(input_tokens, input_tokens + output_tokens) if output_tokens > 0 else [(in_slices[-1][0], 0)]
        reas_slices = _slice_span(input_tokens + output_tokens, input_tokens + billable_out) if reasoning_tokens > 0 else [(in_slices[-1][0], 0)]
        if out_slices is None or reas_slices is None:
            return {
                "status": "incomplete",
                "reason": "marginal_total_gap",
                "currency": currency,
                "total_cost": None,
                "matched_tiers": matched_labels,
                "effective_rates_per_1m": None,
                "breakdown": None,
                "warnings": warnings,
            }
        c_out = 0.0
        for t, span in out_slices:
            if t.get("output") is None:
                return {"status": "incomplete", "reason": "missing_output_price", "currency": currency, "total_cost": None, "matched_tiers": matched_labels, "effective_rates_per_1m": None, "breakdown": None, "warnings": warnings}
            if t["label"] not in matched_labels:
                matched_labels.append(t["label"])
            c_out += span * float(t["output"]) / 1_000_000.0
        c_reas = 0.0
        for t, span in reas_slices:
            if t.get("output") is None:
                return {"status": "incomplete", "reason": "missing_output_price", "currency": currency, "total_cost": None, "matched_tiers": matched_labels, "effective_rates_per_1m": None, "breakdown": None, "warnings": warnings}
            if t["label"] not in matched_labels:
                matched_labels.append(t["label"])
            p_r = float(_resolve_reasoning_price(t, span, warnings))
            c_reas += span * p_r / 1_000_000.0
        last_t = reas_slices[-1][0] if reasoning_tokens > 0 else out_slices[-1][0]

    p_write = float(last_t["cache_write_explicit"]) if last_t.get("cache_write_explicit") is not None else float(last_t["input"])
    c_write = cache_write_tokens * p_write / 1_000_000.0
    total = round(c_miss + c_hit + c_write + c_out + c_reas, 8)

    eff_in = (c_miss * 1_000_000.0 / total_miss) if total_miss > 0 else float(last_t["input"])
    eff_hit = (c_hit * 1_000_000.0 / total_hit) if total_hit > 0 else float(_resolve_cache_hit_price(last_t, cache_mode, False, warnings))
    eff_out = (c_out * 1_000_000.0 / output_tokens) if output_tokens > 0 else float(last_t["output"])
    eff_reas = (c_reas * 1_000_000.0 / reasoning_tokens) if reasoning_tokens > 0 else float(_resolve_reasoning_price(last_t, 0, warnings))

    return {
        "status": "ok",
        "currency": currency,
        "total_cost": total,
        "matched_tiers": matched_labels,
        "effective_rates_per_1m": {
            "input": round(eff_in, 8),
            "cache_hit": round(eff_hit, 8),
            "output": round(eff_out, 8),
            "reasoning": round(eff_reas, 8),
        },
        "breakdown": {
            "input_miss_tokens": total_miss,
            "input_miss_cost": round(c_miss, 8),
            "input_hit_tokens": total_hit,
            "input_hit_cost": round(c_hit, 8),
            "cache_write_tokens": cache_write_tokens,
            "cache_write_cost": round(c_write, 8),
            "output_tokens": output_tokens,
            "output_cost": round(c_out, 8),
            "reasoning_tokens": reasoning_tokens,
            "reasoning_cost": round(c_reas, 8),
            "storage_cost": 0.0,
        },
        "warnings": warnings,
    }
