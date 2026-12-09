# model-selection

模型选型与国内大模型 API 候选库：为 AI 业务节点从 **15 家国内主流原厂与云 MaaS 渠道（41 条模型）** 中筛选合规、稳态、性价比最优的主用与备用商用 API 大模型。

- **给人看**：[`skill/model-selection/使用说明.md`](skill/model-selection/使用说明.md)
- **给 AI 执行**：[`skill/model-selection/SKILL.md`](skill/model-selection/SKILL.md)
- **候选事实库**：[`model-library/`](model-library/)（15 家双池：核心 8 家 + 扩展 7 家）
- **交互看板**：[在线交互看板（GitHub Pages）](https://zhiheng-07.github.io/model-selection/)，或本地 1 秒构建打开 `site/index.html`

> 本仓库仅收录官网公开事实、网信办备案与脱敏经验，不含私有商务协议、API Key 或内部设计档案。

---

## 目录结构

```text
model-selection/
├── README.md                     本文件：概览、安装与协作规范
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

## 本地查看交互看板

`site/index.html` 不直接提交入库，本地构建只需 1 秒（纯 Python 3.8+ 标准库，零外部依赖）：

```bash
python3 model-library/scripts/build_and_check.py --strict
open site/index.html   # Linux 使用 xdg-open site/index.html
```

---

## 安装 Skill（0.2.1）

```bash
git clone https://github.com/Zhiheng-07/model-selection.git ~/model-selection
# 如放到其他目录，请配置环境变量：export MODEL_SELECTION_HOME=<仓库根目录>

ln -s ~/model-selection/skill/model-selection ~/.claude/skills/model-selection   # Claude Code
ln -s ~/model-selection/skill/model-selection ~/.agents/skills/model-selection   # Codex / Antigravity
ln -s ~/model-selection/skill/model-selection ~/.zcode/skills/model-selection    # Zcode
```

- **Orca**：自动跟随其启动的 Claude Code 或 Codex。
- **不会自动加载 skill 的工具**：在项目 `AGENTS.md` 中加入：`做模型选型时，先读 ~/model-selection/skill/model-selection/SKILL.md 并照它执行。` 详见 `skill/model-selection/references/多工具适配.md`。

日常使用前运行 `git pull` 获取最新候选库事实与价格更新。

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
