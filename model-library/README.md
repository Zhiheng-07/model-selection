# model-library · 国内商用大模型 API 候选库

面向 `model-selection`（v0.2.1）的纯事实库与自动化配套工具集，全部脚本采用 Python 3.8+ 纯标准库实现，单文件 HTML 看板零外部依赖。

## 一、目录结构

- `filings.json`：网信办大模型与生成式算法备案注册表（第一层）
- `channels/*.json`：国内厂商原厂与云 MaaS 渠道公共事实（第二层）
- `models/*.json`：「模型 × 渠道」结构化事实条目（第三层）
- `schema/*.schema.json`：三层结构唯一 Schema 规范源
- `catalog.json`：校验、防误继承合并后的标准总表（供 `model-selection` S3/S4 与网页看板共用）
- `site/template.html` → `site/index.html`：交互式比价试算看板与 S4 `configs.jsonl` 复制工具
- `scripts/`：`schema_validate.py`、`pricing_engine.py`、`build_and_check.py`、`estimate_cost.py`、`export_config.py`
- `tests/`：`phase0_samples.json`、`cost_test_cases.json`、`run_phase0_check.py`、`test_phase1_e2e.py`

## 二、常用命令

```bash
# 1. 规范排版、校验三层 JSON、生成 catalog.json 与 site/index.html
python3 model-library/scripts/build_and_check.py --fmt --strict

# 2. S3 资料初筛：按典型长度/缓存/思考/时段估算单次费用并对比参照模型
python3 model-library/scripts/estimate_cost.py \
  --input-tokens 10000 --output-tokens 500 --cache-hit-rate 0.45 \
  --time-window peak --ref-id deepseek-v4-pro@deepseek-official --format markdown

# 3. S4 接口排雷：折算 4 标量单价并导出 configs.jsonl 行
python3 model-library/scripts/export_config.py \
  --id qwen3.7-plus@bailian-beijing --config-id C02-v1 --thinking on --out 配置/configs.jsonl --card-note

# 4. 运行 Phase 0 + Phase 1 全套校验与 Py≡JS 双端算费一致性测试
python3 model-library/tests/run_phase0_check.py
python3 model-library/tests/test_phase1_e2e.py
```
