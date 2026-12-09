#!/usr/bin/env python3
"""Phase 0 样本试填验证与校验器总测脚本（纯 Python 3.8+ 标准库）。"""
import copy
import json
import os
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from pricing_engine import estimate_single_call
from schema_validate import validate_document


def load_json(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return json.load(f)


def main():
    filing_schema = load_json("schema/filing.schema.json")
    channel_schema = load_json("schema/channel.schema.json")
    model_schema = load_json("schema/model.schema.json")
    samples = load_json("tests/phase0_samples.json")
    cost_suite = load_json("tests/cost_test_cases.json")

    # 1. 正向 Schema 校验：filings + 15 channels + 15 models
    errs = validate_document(samples["filings"], filing_schema)
    assert not errs, f"filings validation failed: {errs}"
    print("[PASS] filings 样本校验通过")

    channels = samples["channels"]
    assert len(channels) == 15, f"expected 15 channels, got {len(channels)}"
    channel_ids = set()
    for ch in channels:
        c_errs = validate_document(ch, channel_schema)
        assert not c_errs, f"channel {ch.get('channel_id')} failed: {c_errs}"
        channel_ids.add(ch["channel_id"])
    print(f"[PASS] {len(channels)} 家国内渠道样本全部通过 channel.schema.json")

    models = samples["models"]
    assert len(models) == 15, f"expected 15 models, got {len(models)}"
    model_map = {}
    filing_keys = set(samples["filings"]["filings"].keys())
    for m in models:
        m_errs = validate_document(m, model_schema, check_intervals=True)
        assert not m_errs, f"model {m.get('id')} failed: {m_errs}"
        assert m["channel_id"] in channel_ids, f"unknown channel_id in {m['id']}"
        if m["filing_ref"] is not None:
            assert m["filing_ref"] in filing_keys, f"unknown filing_ref in {m['id']}"
        model_map[m["id"]] = m
    print(f"[PASS] {len(models)} 个代表性复杂模型样本全部通过 model.schema.json 与区间检查")

    # 2. 反向校验测试（5 个必失败用例）
    glm_base = copy.deepcopy(model_map["ZHIPU/GLM-5.4@bailian-beijing"])
    qwen_base = copy.deepcopy(model_map["qwen3.7-plus@bailian-beijing"])

    neg1 = copy.deepcopy(glm_base)
    del neg1["data_terms"]
    assert validate_document(neg1, model_schema, True), "neg1 should fail (third_party_direct missing data_terms)"

    neg2 = copy.deepcopy(glm_base)
    del neg2["sla"]
    assert validate_document(neg2, model_schema, True), "neg2 should fail (third_party_direct missing sla)"

    neg3 = copy.deepcopy(qwen_base)
    neg3["specs"]["context_window_tokens"] = True
    assert validate_document(neg3, model_schema, True), "neg3 should fail (bool in integer field)"

    neg4 = copy.deepcopy(qwen_base)
    neg4["hosting_mode"] = "aggregator"
    assert validate_document(neg4, model_schema, True), "neg4 should fail (invalid hosting_mode enum)"

    neg5 = copy.deepcopy(qwen_base)
    neg5["pricing"]["tiers"][0]["when"]["input_tokens"] = [1000, 1000]
    assert validate_document(neg5, model_schema, True), "neg5 should fail (invalid [min, max) where min >= max)"

    print("[PASS] 5 项反向校验测试全部按预期拦截失败")

    # 3. 算费引擎断言（17 个标准测试样例）
    for case in cost_suite["cases"]:
        cid = case["case_id"]
        m = model_map[case["model_id"]]
        res = estimate_single_call(m["pricing"], case["request"])
        assert res["status"] == case["expected_status"], (
            f"{cid}: expected status {case['expected_status']}, got {res['status']} ({res})"
        )
        assert res["matched_tiers"] == case["expected_matched_tiers"], (
            f"{cid}: expected tiers {case['expected_matched_tiers']}, got {res['matched_tiers']}"
        )
        exp_cost = case["expected_total_cost"]
        if exp_cost is None:
            assert res["total_cost"] is None, f"{cid}: expected None cost, got {res['total_cost']}"
        else:
            assert res["total_cost"] is not None, f"{cid}: unexpected None cost"
            diff = abs(res["total_cost"] - exp_cost)
            assert diff < 1e-8, f"{cid}: expected {exp_cost}, got {res['total_cost']} (diff={diff})"
    print(f"[PASS] {len(cost_suite['cases'])} 项算费断言与手算结果 100% 吻合")
    print("Phase 0 全部验证通过！")


if __name__ == "__main__":
    main()
