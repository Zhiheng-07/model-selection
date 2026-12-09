#!/usr/bin/env python3
"""Phase 1 端到端闭环验证：Py≡JS 算费同测、HTML 零依赖与语法检查、三方直供非继承、sixnet 算费与 export_config -> run_eval 联调。"""
import json
import os
import re
import subprocess
import sys
import tempfile

LIB_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
REPO_ROOT = os.path.normpath(os.path.join(LIB_ROOT, ".."))
SCRIPTS_DIR = os.path.join(LIB_ROOT, "scripts")
sys.path.insert(0, SCRIPTS_DIR)

from pricing_engine import estimate_single_call


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def test_py_js_parity():
    with open(os.path.join(REPO_ROOT, "site", "template.html"), "r", encoding="utf-8") as f:
        tpl = f.read()
    m = re.search(
        r"// === PRICING_ENGINE_START ===(.*?)// === PRICING_ENGINE_END ===",
        tpl,
        re.S,
    )
    assert m, "未找到 PRICING_ENGINE_START/END 标记"
    engine_js = m.group(1)

    samples = load_json(os.path.join(LIB_ROOT, "tests", "phase0_samples.json"))
    cost_suite = load_json(os.path.join(LIB_ROOT, "tests", "cost_test_cases.json"))
    model_map = {item["id"]: item for item in samples["models"]}
    cases = cost_suite["cases"]

    py_results = {}
    for c in cases:
        py_results[c["case_id"]] = estimate_single_call(model_map[c["model_id"]]["pricing"], c["request"])

    with tempfile.TemporaryDirectory() as tmpd:
        runner_js = os.path.join(tmpd, "run_js_parity.js")
        js_code = (
            engine_js
            + "\n"
            + "const fs = require('fs');\n"
            + "const samples = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));\n"
            + "const suite = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));\n"
            + "const map = Object.fromEntries(samples.models.map(m => [m.id, m]));\n"
            + "const out = {};\n"
            + "for (const c of suite.cases) {\n"
            + "  out[c.case_id] = estimateSingleCall(map[c.model_id].pricing, c.request);\n"
            + "}\n"
            + "console.log(JSON.stringify(out));\n"
        )
        with open(runner_js, "w", encoding="utf-8") as f:
            f.write(js_code)

        res = subprocess.run(
            [
                "node",
                runner_js,
                os.path.join(LIB_ROOT, "tests", "phase0_samples.json"),
                os.path.join(LIB_ROOT, "tests", "cost_test_cases.json"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        js_results = json.loads(res.stdout)

    assert len(py_results) == 17, f"expected 17 cases, got {len(py_results)}"
    for cid, py_r in py_results.items():
        js_r = js_results[cid]
        assert py_r["status"] == js_r["status"], f"{cid}: status mismatch {py_r['status']} vs {js_r['status']}"
        assert py_r["matched_tiers"] == js_r["matched_tiers"], f"{cid}: tiers mismatch"
        if py_r["total_cost"] is None:
            assert js_r["total_cost"] is None, f"{cid}: expected null cost in JS"
        else:
            assert abs(py_r["total_cost"] - js_r["total_cost"]) < 1e-8, f"{cid}: cost drift {py_r['total_cost']} vs {js_r['total_cost']}"
            for k in ("input", "cache_hit", "output", "reasoning"):
                assert abs(py_r["effective_rates_per_1m"][k] - js_r["effective_rates_per_1m"][k]) < 1e-8, f"{cid}: rate[{k}] drift"
    print("[PASS] Python 与网页 JS 17/17 算费测试结果 100% 一致")


def test_site_html_integrity():
    index_path = os.path.join(REPO_ROOT, "site", "index.html")
    assert os.path.exists(index_path), "缺少 site/index.html，请先运行 build_and_check.py"
    with open(index_path, "r", encoding="utf-8") as f:
        html = f.read()

    assert not re.search(r"<(script|link)\b[^>]+https?://", html, re.I), "检测到外部 CDN script/link 引用"
    zdr_m = re.search(r'<input[^>]*id="flt-zdr"[^>]*>', html)
    assert zdr_m and "checked" not in zdr_m.group(0), "ZDR 筛选复选框默认必须未勾选"

    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, re.S)
    assert scripts, "site/index.html 未找到内联 script"
    with tempfile.TemporaryDirectory() as tmpd:
        for idx, sc in enumerate(scripts):
            js_file = os.path.join(tmpd, f"inline_{idx}.js")
            with open(js_file, "w", encoding="utf-8") as f:
                f.write(sc)
            subprocess.run(["node", "--check", js_file], check=True)
    print("[PASS] site/index.html 内联 JS node --check 通过且零外部 CDN")


def test_catalog_inheritance():
    catalog = load_json(os.path.join(LIB_ROOT, "catalog.json"))
    by_id = {m["id"]: m for m in catalog["models"]}
    assert by_id["ZHIPU/GLM-5.3@bailian-beijing"]["_field_sources"]["data_terms"] == "model"
    assert by_id["ZHIPU/GLM-5.3@bailian-beijing"]["_field_sources"]["sla"] == "model"
    assert by_id["ZHIPU/GLM-5.3@bailian-beijing"]["sla"]["availability"] == "none_guaranteed_by_platform"
    assert by_id["qwen3.7-plus@bailian-beijing"]["_field_sources"]["data_terms"] == "channel"
    assert by_id["qwen3.7-plus@bailian-beijing"]["_field_sources"]["sla"] == "channel"
    assert by_id["qwen3.7-plus@bailian-beijing"]["sla"]["availability"] == "99.9%"
    print("[PASS] catalog.json 继承与 third_party_direct 非继承标记核验通过")


def test_sixnet_s3_and_s4_pipeline():
    est_script = os.path.join(SCRIPTS_DIR, "estimate_cost.py")
    exp_script = os.path.join(SCRIPTS_DIR, "export_config.py")
    skill_root = os.path.join(REPO_ROOT, "model-selection")
    if not os.path.isdir(skill_root):
        skill_root = os.path.join(REPO_ROOT, "skill", "model-selection")
    run_eval = os.path.join(skill_root, "scripts", "run_eval.py")
    smoke_q = os.path.join(skill_root, "assets", "排雷题库", "01-结构化输出.题目.jsonl")

    # S3 AIN-01
    r1 = subprocess.run(
        [sys.executable, est_script, "--input-tokens", "5000", "--output-tokens", "20", "--cache-hit-rate", "0.9", "--time-window", "peak", "--format", "json"],
        capture_output=True, text=True, check=True,
    )
    rows1 = {x["id"]: x for x in json.loads(r1.stdout)["results"]}
    assert abs(rows1["deepseek-flash@deepseek-official"]["total_cost"] - 0.00134) < 1e-8

    # S3 AIN-03
    r3 = subprocess.run(
        [sys.executable, est_script, "--input-tokens", "10000", "--output-tokens", "500", "--cache-hit-rate", "0.45", "--time-window", "peak", "--ref-id", "deepseek-v4-pro@deepseek-official", "--format", "json"],
        capture_output=True, text=True, check=True,
    )
    rows3 = {x["id"]: x for x in json.loads(r3.stdout)["results"]}
    expected_ain03 = {
        "deepseek-flash@deepseek-official": 0.01518,
        "deepseek-v4-pro@deepseek-official": 0.06435,
        "qwen3.7-plus@bailian-beijing": 0.0168,
        "qwen3.8-flash@bailian-beijing": 0.0062,
        "doubao-seed-2-1-pro-260915@volcengine-ark-beijing": 0.0534,
        "ZHIPU/GLM-5.3@bailian-beijing": 0.067,
    }
    for mid, exp in expected_ain03.items():
        got = rows3[mid]["total_cost"]
        assert abs(got - exp) < 1e-8, f"AIN-03 {mid}: expected {exp}, got {got}"
    print("[PASS] sixnet AIN-01 / AIN-03 全 6 款模型 S3 估算与手算 100% 吻合")

    # S4 export_config -> run_eval --dry-run
    with tempfile.TemporaryDirectory() as tmpd:
        cfgs = os.path.join(tmpd, "configs.jsonl")
        runs_out = os.path.join(tmpd, "runs.jsonl")
        subprocess.run(
            [sys.executable, exp_script, "--id", "deepseek-v4-pro@deepseek-official", "--config-id", "C04-v1", "--role", "reference", "--thinking", "low", "--time-window", "peak", "--out", cfgs],
            check=True,
        )
        subprocess.run(
            [sys.executable, exp_script, "--id", "qwen3.7-plus@bailian-beijing", "--config-id", "C02-v1", "--role", "candidate", "--thinking", "on", "--out", cfgs],
            check=True,
        )
        for cid in ("C04-v1", "C02-v1"):
            subprocess.run(
                [sys.executable, run_eval, "--configs", cfgs, "--config", cid, "--samples", smoke_q, "--limit", "1", "--out", runs_out, "--dry-run"],
                check=True,
            )
        with open(runs_out, "r", encoding="utf-8") as f:
            lines = [json.loads(ln) for ln in f if ln.strip()]
        assert len(lines) == 2
        assert all(rec["status"] == "ok" and rec["cost"] > 0 for rec in lines)
    print("[PASS] export_config.py -> run_eval.py --dry-run 端到端链路验证通过")


def main():
    test_py_js_parity()
    test_site_html_integrity()
    test_catalog_inheritance()
    test_sixnet_s3_and_s4_pipeline()
    print("Phase 1 全部端到端验证通过！")


if __name__ == "__main__":
    main()
