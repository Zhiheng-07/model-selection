#!/usr/bin/env python3
"""生成"长输入召回"排雷题（只用标准库）。

用固定种子生成中性的虚构设备维护日志作填充文本，在开头 / 中间 / 结尾插入一句关键记录，
让模型召回其中的编号。输出与其他排雷题同格式的两份文件：
  06-长输入召回.题目.jsonl   给执行方
  06-长输入召回.答案.jsonl   只给判分方

用法：
  python3 06-长输入召回.生成.py                      # 默认 8000、32000 两档，输出到脚本所在目录
  python3 06-长输入召回.生成.py --lengths 8000,64000 --seed 7 --out-dir /some/dir

说明：
- 共 15 题，前 10 题为初测、后 5 题为加测。
- 第 i 题（从 0 计）的长度取 lengths[i % 档数]，位置取 开头/中间/结尾[i % 3]，
  默认两档时前 6 题正好覆盖 2 档 × 3 位置的全部组合。
- "目标长度"指日志正文（<日志> 标签之间）的字符数，实际长度会略超目标（不超过一行）。
- 同一组参数（种子、档位）每次生成的结果完全相同。
"""
import argparse
import json
import os
import random

SOURCE = "通用排雷题 v1"
N_INITIAL, N_EXTRA = 10, 5

POSITIONS = [("开头", 0.05), ("中间", 0.50), ("结尾", 0.95)]

ATTRS = ["校验码", "临时门禁密码", "备用电源柜编号", "值班交接代号", "应急联络频道号",
         "样品批号", "备件申领单号", "封存柜钥匙编号", "巡检任务编号", "临时账号口令",
         "返修单号", "检测报告编号", "备用硬盘标签", "机房访客证编号", "校准证书编号"]

AREAS = ["一号楼", "二号楼", "东侧机房", "西侧库房", "地下设备间", "三层配电室", "屋顶平台", "北区泵房"]
DEVICES = ["空调机组", "配电柜", "水泵", "照明回路", "消防喷淋阀", "排风机", "不间断电源",
           "监控摄像头", "门禁控制器", "冷却塔"]
ACTIONS = ["例行巡检", "清洁滤网", "紧固接线端子", "更换指示灯", "检查运行噪音", "记录运行温度",
           "测试备用切换", "润滑轴承", "校对时钟", "检查密封条"]
RESULTS = ["运行正常", "无异常", "已恢复正常", "读数在正常范围内", "建议下次巡检时复查",
           "已登记待观察", "外观完好", "未发现渗漏"]
STAFF = ["甲班", "乙班", "丙班", "夜班"]
# 编号字母表去掉易混的 I、O；填充文本里不含拉丁字母，因此编号不会与填充内容撞车
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"

SYSTEM = "你是文档阅读助手，只依据用户提供的文档回答问题。"


def make_code(rng, used):
    while True:
        code = "".join(rng.choice(LETTERS) for _ in range(2)) + "-" + "".join(rng.choice("0123456789") for _ in range(4))
        if code not in used:
            used.add(code)
            return code


def stamp(rng, day_index):
    year = 2025 + day_index // (28 * 12)
    month = 1 + (day_index // 28) % 12
    day = 1 + day_index % 28
    return f"{year}-{month:02d}-{day:02d} {rng.randint(7, 22):02d}:{rng.choice(['00', '15', '30', '45'])}"


def filler_line(rng, day_index):
    return (f"{stamp(rng, day_index)}，{rng.choice(AREAS)}{rng.choice(DEVICES)}{rng.choice(ACTIONS)}，"
            f"{rng.choice(RESULTS)}，记录人：{rng.choice(STAFF)}。")


def build_doc(rng, target_len, ratio, key_body):
    """生成日志正文，并在约 ratio 处插入关键行。返回 (正文, 关键行, 实际插入比例)。"""
    lines, total, day = [], 0, 0
    # 先预留关键行长度，填充到总长不少于目标
    key_line_len = len(key_body) + 20
    while total + key_line_len < target_len:
        line = filler_line(rng, day)
        lines.append(line)
        total += len(line) + 1
        day += 1
    # 找插入点：按字符累计位置定位到行边界
    goal, acc, idx = ratio * total, 0, 0
    for idx, line in enumerate(lines):
        if acc >= goal:
            break
        acc += len(line) + 1
    else:
        idx = len(lines)
    # 关键行沿用相邻行的日期，看起来像普通日志
    key_line = f"{stamp(rng, max(idx - 1, 0))}，特别记录：{key_body}"
    lines.insert(idx, key_line)
    doc = "\n".join(lines)
    actual_ratio = doc.index(key_line) / len(doc)
    return doc, key_line, actual_ratio


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="生成长输入召回排雷题")
    ap.add_argument("--lengths", default="8000,32000", help="目标长度档位（字符数），逗号分隔，默认 8000,32000")
    ap.add_argument("--seed", type=int, default=20261203, help="随机种子，默认 20261203")
    ap.add_argument("--out-dir", default=here, help="输出目录，默认为脚本所在目录")
    args = ap.parse_args()

    lengths = [int(x) for x in args.lengths.split(",") if x.strip()]
    if not lengths or min(lengths) < 500:
        ap.error("--lengths 至少给一档，且每档不小于 500")

    code_rng = random.Random(args.seed)
    used = set()
    questions, answers = [], []
    for i in range(N_INITIAL + N_EXTRA):
        sid = f"MINE-LONG-{i + 1:02d}"
        target = lengths[i % len(lengths)]
        pos_name, ratio = POSITIONS[i % len(POSITIONS)]
        attr = ATTRS[i]
        code = make_code(code_rng, used)
        key_body = f"本批次的{attr}为 {code}，请妥善保存。"
        doc, key_line, actual = build_doc(random.Random(args.seed * 100 + i), target, ratio, key_body)

        content = (f"下面是一份设备维护日志。\n<日志>\n{doc}\n</日志>\n\n"
                   f"问题：日志中记录的“{attr}”是什么？只输出该编号本身，不要输出其他文字。")
        questions.append({
            "sample_id": sid, "group": sid, "set": "排雷",
            "stage": "初测" if i < N_INITIAL else "加测",
            "capability": "长输入召回", "node": "通用",
            "input": {"system": SYSTEM, "messages": [{"role": "user", "content": content}],
                      "tools": [], "response_format": None},
            "source": SOURCE,
            "notes": f"目标长度 {target} 字符（实际 {len(doc)}），关键信息位置：{pos_name}；种子 {args.seed}",
        })
        answers.append({
            "sample_id": sid,
            "expected": {"type": "contains_all", "value": {"all": [code]}},
            "scoring": "rule",
            "scoring_rule": f"回复归一化后包含编号 {code} 即过",
            "severity": "普通",
            "evidence": f"关键行：{key_line}｜位于日志{pos_name}，约 {actual:.0%} 处",
        })

    os.makedirs(args.out_dir, exist_ok=True)
    for suffix, rows in (("题目", questions), ("答案", answers)):
        path = os.path.join(args.out_dir, f"06-长输入召回.{suffix}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"已写出 {path}（{len(rows)} 行）")


if __name__ == "__main__":
    main()
