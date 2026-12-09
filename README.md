# model-selection

模型选型与国内大模型 API 候选库：为 AI 业务节点从 **15 家国内主流原厂与云 MaaS 渠道（41 条模型）** 中筛选合规、稳态、性价比最优的主用与备用商用 API 大模型。

- **给人看**：[`skill/model-selection/使用说明.md`](skill/model-selection/使用说明.md)
- **给 AI 执行**：[`skill/model-selection/SKILL.md`](skill/model-selection/SKILL.md)
- **候选事实库**：[`model-library/`](model-library/)（15 家双池：核心 8 家 + 扩展 7 家）
- **交互看板**：[在线交互看板（GitHub Pages）](https://zhiheng-07.github.io/model-selection/)，或本地 1 秒构建打开 `site/index.html`

> 本仓库仅收录官网公开事实、网信办备案与脱敏经验，不含私有商务协议、API Key 或内部设计档案。

---

## 如何使用

按你的使用需求选择下面任意一种方式即可；日常使用前建议在本地执行 `git pull` 同步最新的候选库定价与规则。

### 方式一：只查价格与对比模型（免安装，打开即用）

1. 直接打开 [**GitHub Pages 在线看板**](https://zhiheng-07.github.io/model-selection/)（或在仓库根目录本地 1 秒构建：`python3 model-library/scripts/build_and_check.py --strict && open site/index.html`）。
2. **三步完成对比**：
   - **选场景调参数（左栏）**：选择最接近业务的预设（「分类 / 路由」「长文摘要」「复杂推理」「离线批处理」），或微调输入/输出 Token、缓存命中率、深度思考与 Batch 参数；
   - **筛梯队与门槛（筛选条）**：按定位梯队、关键词/厂商/渠道过滤，按需勾选 `需图片` / `需视频` / `严格 JSON` / `不用于训练` / `仅看支持 ZDR`（**ZDR 默认不勾选**）；
   - **定参照与查详情（主表 + 抽屉）**：点击任意行 **`设为参照`** 标出 `100% / ≤150% / >150%` 价格线，点击金额展开逐项算费公式，点击 **`详情`** 查看网信办备案、隐私/SLA 归属与官方出处并一键复制配置行。

### 方式二：安装 Skill，让 AI 带你跑完六步模型选型

适用 **Claude Code、Codex、Antigravity、Zcode、Orca** 等编程 Agent。

#### 1. 安装（`0.2.1`）

```bash
git clone https://github.com/Zhiheng-07/model-selection.git ~/model-selection
# 如放到其他目录，请配置环境变量：export MODEL_SELECTION_HOME=<仓库根目录>

ln -s ~/model-selection/skill/model-selection ~/.claude/skills/model-selection   # Claude Code
ln -s ~/model-selection/skill/model-selection ~/.agents/skills/model-selection   # Codex / Antigravity
ln -s ~/model-selection/skill/model-selection ~/.zcode/skills/model-selection    # Zcode
```

- **Orca**：自动跟随其启动的 Claude Code 或 Codex。
- **不会自动加载 skill 的工具**：在项目 `AGENTS.md` 中加入：`做模型选型时，先读 ~/model-selection/skill/model-selection/SKILL.md 并照它执行。` 详见 `skill/model-selection/references/多工具适配.md`。

#### 2. 触发与使用

1. 进入你的业务项目目录，直接对 AI 说「**做模型选型**」（或触发 `/model-selection`）。
2. AI 会自动读取 `model-library/catalog.json`，并在项目下建 `模型选型/` 工作区，按六步流程推进：
   `S1 读 PRD 拆调用点 → S2 需求卡 → S3 资料初筛（免费）→ S4 接口排雷 → S5 单点评测 → S6 报告与拍板`
3. **人只需参与 4 处拍板**：S2 确认需求卡与参照价格线、S5 核对题库与抽检、S6 看双格式报告（飞书 md + 可汇报 HTML）定主用/备用模型、以及仅改需求时的 PRD 变更交接；其余算费、排雷与统计均由脚本自动执行。
4. **API Key 使用方式**：S1–S3 全程不发请求、不需要 API Key；进入 S4/S5 时，仅在终端为初筛入围的 3–4 家候选平台临时设置环境变量（如 `export DASHSCOPE_API_KEY=<你的API_KEY>`），**切勿把 Key 写入仓库或任何配置文件**。
5. 完整流程与常见避坑见 [`skill/model-selection/使用说明.md`](skill/model-selection/使用说明.md)。

### 方式三：单独调用 CLI 脚本（算费 / 导出配置 / 排雷运行）

纯 Python 3.8+ 标准库，零外部依赖，适合自动化流水线或手动验证：

```bash
# 1）S3 按业务场景算费比价（输出与网页看板完全同源）
python3 model-library/scripts/estimate_cost.py \
  --input-tokens 10000 --output-tokens 800 --cache-hit-rate 0.45 \
  --ref-id deepseek-v4-pro@deepseek-official

# 2）S4 导出评测配置行 configs.jsonl
python3 model-library/scripts/export_config.py \
  --id qwen3.7-plus@bailian-beijing --config-id C02-v1 --role candidate \
  --thinking off --input-tokens 10000 --output-tokens 800 --out /tmp/configs.jsonl

# 3）排雷运行器：先加 --dry-run 离线演练格式；去掉 --dry-run 并 export 对应环境变量即发真实请求
python3 skill/model-selection/scripts/run_eval.py \
  --configs /tmp/configs.jsonl --config C02-v1 \
  --samples skill/model-selection/assets/排雷题库/01-结构化输出.题目.jsonl \
  --out /tmp/runs.jsonl --limit 2 --dry-run

# 4）自动判分与判定树汇总
python3 skill/model-selection/scripts/grade_smoke.py \
  --samples skill/model-selection/assets/排雷题库/01-结构化输出.题目.jsonl \
  --answers skill/model-selection/assets/排雷题库/01-结构化输出.答案.jsonl \
  --runs /tmp/runs.jsonl --out /tmp/scores.jsonl
```

---

## 目录结构

```text
model-selection/
├── README.md                     本文件：概览、使用方法与协作规范
├── .gitignore                    忽略 site/index.html、__pycache__、.env 等构建产物
├── skill/model-selection/        skill 0.2.1 本体（链接到各 AI 工具）
│   ├── SKILL.md                  主控规程：六步流程、停点与硬约束
│   ├── 使用说明.md                人工使用手册
│   ├── references/               S1–S6 分步细则与数据规则
│   ├── assets/                   需求卡/记录卡模板与通用排雷题库
│   ├── scripts/                  统计、运行器（run_eval.py）与指针检查
│   └── examples/sixnet/          六网回放示例
├── model-library/                三层 JSON 模型候选库（唯一事实源）
│   ├── README.md                 字段说明与算费脚本用法
│   ├── 更新规则.md                PR 核查规范、防误继承规则与脱敏经验格式
│   ├── 合规参考.md                法规与网信办备案参考口径
│   ├── filings.json              【第 1 层】15 家厂商大模型/算法备案注册表
│   ├── channels/                 【第 2 层】15 家渠道配置、隐私/SLA 默认值与巡检规则
│   ├── models/                   【第 3 层】41 条「模型 × 渠道」结构化事实 JSON
│   ├── catalog.json              校验合并总表（含 _field_sources 来源标注）
│   ├── schema/                   JSON Schema 规范定义
│   ├── scripts/                  build_and_check / estimate_cost / export_config / weekly_patrol
│   └── tests/                    Phase 0/1/3 一致性与回归测试套件
├── site/
│   └── template.html             零外部 CDN 交互式比价与试算看板模板（CI 自动部署 Pages）
└── .github/workflows/
    ├── ci-deploy.yml             Schema 严格校验 + Py≡JS 算费同测 + gitleaks + Pages 部署
    └── weekly-patrol.yml         双池官网自动巡检（Core 周更 / Extended 双周）
```

---

## 维护与提 PR 规范

1. 修改模型或渠道事实前，先读 [`model-library/更新规则.md`](model-library/更新规则.md)（严格仅采信官方来源，未查实项留 `null` / `unverified` 写入 `unverified[]`，严禁猜测）。
2. 本地提交前必须全部通过以下校验（与 CI 完全一致）：
   ```bash
   python3 model-library/scripts/build_and_check.py --fmt --strict
   python3 model-library/tests/run_phase0_check.py
   python3 model-library/tests/test_phase1_e2e.py
   python3 model-library/tests/test_phase3_release.py
   python3 skill/model-selection/scripts/pointer_check.py skill/model-selection
   ```
3. 国内环境若需手动兜底运行官网巡检：
   ```bash
   python3 model-library/scripts/weekly_patrol.py --pool core --snapshot-dir /tmp/patrol-snapshots
   ```

---

## 版本记录

| 版本 | 日期 | 说明 |
|---|---|---|
| 0.2.1 | 2026-12-08 | 上线三层 JSON 模型候选库（15 家双池 / 41 条模型）、Py≡JS 双端同源算费与交互看板、双池自动巡检及 Pages 发布流水线；统一 ZDR 口径 |
| 0.2.0 | 2026-12-07 | 对齐架构图 v4：参照与基线分离、六步细则、13 份模板、5 个标准库脚本全量校验 |
| 0.1.0 | 2026-12-03 | 第一版：方法、模板、记录格式、统计工具、通用排雷题、候选库初版、六网回放示例 |
