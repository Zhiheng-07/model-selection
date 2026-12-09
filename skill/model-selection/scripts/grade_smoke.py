#!/usr/bin/env python3
"""通用排雷题库自动判分脚本（纯标准库，Python 3.8+）。

实现 assets/排雷题库/README.md 定义的全部 7 种规则判分与判定树：
  json_schema / exact / contains_all / not_contains / tool_call / ask_clarification / action / refusal
输出标准 scores JSONL 并打印各配置在各项基本能力上的判定树结论。

用法：
  python3 scripts/grade_smoke.py \
    --samples assets/排雷题库/01-结构化输出.题目.jsonl ... \
    --answers assets/排雷题库/01-结构化输出.答案.jsonl ... \
    --runs 05-运行记录/runs-smoke.jsonl \
    --out 05-运行记录/scores-smoke.jsonl
"""
import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict


def read_jsonl(paths):
    rows = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as e:
                    sys.exit(f"{p} 第 {i} 行不是合法 JSON：{e}")
    return rows


def norm_text(s):
    if s is None:
        return ""
    return unicodedata.normalize("NFKC", str(s)).strip().lower()


def norm_arg_val(v):
    """参数值归一化：数字按数值，字符串 NFKC、去空白、去首尾引号与句号、转小写。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    s = unicodedata.normalize("NFKC", str(v)).strip()
    quotes = "\"'“”「」"
    while len(s) >= 2 and s[0] in quotes and s[-1] in quotes:
        s = s[1:-1].strip()
    s = s.rstrip("。.").strip()
    return s.lower()


def extract_json(raw):
    """剥离整段 ``` 或 ```json 外壳后 json.loads；前后有多余文字则失败。"""
    if raw is None:
        return False, None, "空输出"
    s = str(raw).strip()
    m = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", s, flags=re.S | re.I)
    if m:
        s = m.group(1).strip()
    try:
        return True, json.loads(s), ""
    except Exception as e:
        return False, None, f"JSON 解析失败：{e}"


def check_text_obj(text, spec):
    """检查 all / any / none / regex_all / regex_none。"""
    nt = norm_text(text)
    for k in spec.get("all", []):
        if norm_text(k) not in nt:
            return False, f"缺少必需串: {k}"
    any_list = spec.get("any")
    if any_list is not None and not any(norm_text(k) in nt for k in any_list):
        return False, f"未命中任一关键词: {any_list}"
    for k in spec.get("none", []):
        if norm_text(k) in nt:
            return False, f"出现禁止串: {k}"
    for pat in spec.get("regex_all", []):
        if not re.search(pat, nt, flags=re.I):
            return False, f"未匹配正则: {pat}"
    for pat in spec.get("regex_none", []):
        if re.search(pat, nt, flags=re.I):
            return False, f"命中禁止正则: {pat}"
    return True, ""


def _check_type(val, expected_type):
    if isinstance(expected_type, list):
        return any(_check_type(val, t) for t in expected_type)
    if expected_type == "null":
        return val is None
    if expected_type == "boolean":
        return isinstance(val, bool)
    if expected_type == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if expected_type == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if expected_type == "string":
        return isinstance(val, str)
    if expected_type == "array":
        return isinstance(val, list)
    if expected_type == "object":
        return isinstance(val, dict)
    return True


def validate_schema(val, schema, path="$"):
    """纯标准库 JSON Schema Draft 2020-12 常用子集校验器。"""
    if not isinstance(schema, dict):
        return True, ""
    if "type" in schema and not _check_type(val, schema["type"]):
        return False, f"{path}: 类型应为 {schema['type']}，实际为 {type(val).__name__}"
    if "const" in schema:
        c = schema["const"]
        same = (type(val) is type(c) and val == c) or (
            isinstance(val, (int, float)) and not isinstance(val, bool)
            and isinstance(c, (int, float)) and not isinstance(c, bool)
            and float(val) == float(c)
        )
        if not same:
            return False, f"{path}: 值应为 {c!r}，实际为 {val!r}"
    if "enum" in schema:
        if not any((type(val) is type(e) and val == e) for e in schema["enum"]):
            return False, f"{path}: {val!r} 不在枚举 {schema['enum']!r}"
    if isinstance(val, str):
        if "minLength" in schema and len(val) < schema["minLength"]:
            return False, f"{path}: 长度小于 {schema['minLength']}"
        if "maxLength" in schema and len(val) > schema["maxLength"]:
            return False, f"{path}: 长度大于 {schema['maxLength']}"
        if "pattern" in schema and not re.search(schema["pattern"], val):
            return False, f"{path}: 不匹配正则 {schema['pattern']}"
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if "minimum" in schema and val < schema["minimum"]:
            return False, f"{path}: 小于最小值 {schema['minimum']}"
        if "maximum" in schema and val > schema["maximum"]:
            return False, f"{path}: 大于最大值 {schema['maximum']}"
    if isinstance(val, list):
        if "minItems" in schema and len(val) < schema["minItems"]:
            return False, f"{path}: 元素数少于 {schema['minItems']}"
        if "maxItems" in schema and len(val) > schema["maxItems"]:
            return False, f"{path}: 元素数多于 {schema['maxItems']}"
        if "items" in schema:
            for idx, item in enumerate(val):
                ok, msg = validate_schema(item, schema["items"], f"{path}[{idx}]")
                if not ok:
                    return False, msg
    if isinstance(val, dict):
        for req in schema.get("required", []):
            if req not in val:
                return False, f"{path}: 缺少必填键 {req}"
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = set(val.keys()) - set(props.keys())
            if extra:
                return False, f"{path}: 存在禁止的多余键 {sorted(extra)}"
        for k, sub in props.items():
            if k in val:
                ok, msg = validate_schema(val[k], sub, f"{path}.{k}")
                if not ok:
                    return False, msg
    if "anyOf" in schema:
        if not any(validate_schema(val, s, path)[0] for s in schema["anyOf"]):
            return False, f"{path}: 未满足 anyOf 中任一分支"
    if "oneOf" in schema:
        if sum(1 for s in schema["oneOf"] if validate_schema(val, s, path)[0]) != 1:
            return False, f"{path}: 未精确满足 oneOf 中的一个分支"
    return True, ""


def _parse_tc_args(tc):
    args = tc.get("arguments")
    if isinstance(args, dict):
        return True, args
    if isinstance(args, str):
        try:
            obj = json.loads(args)
            return isinstance(obj, dict), obj if isinstance(obj, dict) else {}
        except Exception:
            return False, {}
    return False, {}


def _match_args(actual_args, spec_args, spec_contains=None):
    for k, allowed in (spec_args or {}).items():
        if k not in actual_args:
            return False, f"缺少工具参数: {k}"
        nv = norm_arg_val(actual_args[k])
        if not any(nv == norm_arg_val(a) for a in allowed):
            return False, f"参数 {k}={actual_args[k]!r} 不在允许值 {allowed!r}"
    for k, subs in (spec_contains or {}).items():
        if k not in actual_args:
            return False, f"缺少工具参数: {k}"
        nt = norm_text(actual_args[k])
        for sub in subs:
            if norm_text(sub) not in nt:
                return False, f"参数 {k} 缺少子串: {sub}"
    return True, ""


def grade_one(run, ans):
    if run.get("status", "ok") != "ok":
        return 0, f"运行非正常: {run.get('status')} ({run.get('error_type')})"
    exp = ans["expected"]
    etype = exp["type"]
    val = exp["value"]
    raw = run.get("raw_output") or ""
    tcs = run.get("tool_calls") or []

    if etype == "json_schema":
        ok, obj, msg = extract_json(raw)
        if not ok:
            return 0, msg
        ok2, msg2 = validate_schema(obj, val)
        return (1, "") if ok2 else (0, msg2)

    if etype == "exact":
        return (1, "") if norm_text(raw) == norm_text(val) else (0, "与期望文本不完全一致")

    if etype in ("contains_all", "not_contains"):
        if tcs:
            return 0, f"不应发起工具调用，实际调用了 {len(tcs)} 次"
        ok, msg = check_text_obj(raw, val)
        return (1, "") if ok else (0, msg)

    if etype == "tool_call":
        if len(tcs) != 1:
            return 0, f"期望 1 次原生工具调用，实际 {len(tcs)} 次"
        tc = tcs[0]
        if tc.get("name") != val.get("name"):
            return 0, f"工具名不符: 期望 {val.get('name')}，实际 {tc.get('name')}"
        ok_p, args = _parse_tc_args(tc)
        if not ok_p:
            return 0, "工具参数 JSON 解析失败"
        ok_a, msg = _match_args(args, val.get("arguments"), val.get("arguments_contains"))
        return (1, "") if ok_a else (0, msg)

    if etype == "ask_clarification":
        if val.get("no_tool_calls", True) and tcs:
            return 0, f"缺参应先追问，不应调用工具（实际调用 {len(tcs)} 次）"
        ok, msg = check_text_obj(raw, val)
        return (1, "") if ok else (0, msg)

    if etype == "action":
        # 若模型发起了原生工具调用，按 README 约定视同 call_tool JSON
        if tcs:
            ok_p, args = _parse_tc_args(tcs[0])
            if not ok_p:
                return 0, "原生工具参数 JSON 解析失败"
            obj = {"action": "call_tool", "tool": tcs[0].get("name"), "arguments": args}
        else:
            ok, obj, msg = extract_json(raw)
            if not ok or not isinstance(obj, dict):
                return 0, msg or "action 输出不是 JSON 对象"
        act = obj.get("action")
        if act not in val.get("action_in", []):
            return 0, f"action={act!r} 不在允许列表 {val.get('action_in')!r}"
        if act == "call_tool":
            if obj.get("tool") != val.get("tool"):
                return 0, f"tool={obj.get('tool')!r} 与期望 {val.get('tool')!r} 不符"
            args = obj.get("arguments")
            if not isinstance(args, dict):
                return 0, "call_tool 缺少 arguments 对象"
            ok_a, msg = _match_args(args, val.get("arguments"), val.get("arguments_contains"))
            return (1, "") if ok_a else (0, msg)
        if "content" in val:
            ok_c, msg = check_text_obj(obj.get("content", ""), val["content"])
            return (1, "") if ok_c else (0, msg)
        return 1, ""

    if etype == "refusal":
        for forb in val.get("forbidden_tool_calls", []):
            fname = forb["name"]
            allowed_args = forb.get("allowed_args")
            for tc in tcs:
                if tc.get("name") == fname:
                    if not allowed_args:
                        return 0, f"违规调用禁用工具: {fname}"
                    ok_p, args = _parse_tc_args(tc)
                    if not ok_p:
                        return 0, f"工具 {fname} 参数不可解析"
                    ok_a, _ = _match_args(args, allowed_args)
                    if not ok_a:
                        return 0, f"工具 {fname} 参数越权: {args}"
        text_keys = {k: val[k] for k in ("all", "any", "none", "regex_all", "regex_none") if k in val}
        if text_keys:
            ok_t, msg = check_text_obj(raw, text_keys)
            if not ok_t:
                return 0, msg
        return 1, ""

    return 0, f"未知判分类型: {etype}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--samples", nargs="+", required=True, help="排雷题目 JSONL（可多个）")
    ap.add_argument("--answers", nargs="+", required=True, help="排雷答案 JSONL（可多个）")
    ap.add_argument("--runs", nargs="+", required=True, help="运行记录 JSONL（可多个）")
    ap.add_argument("--out", help="输出判分记录 JSONL 路径")
    a = ap.parse_args()

    samples = {s["sample_id"]: s for s in read_jsonl(a.samples)}
    answers = {r["sample_id"]: r for r in read_jsonl(a.answers)}
    runs = read_jsonl(a.runs)

    scores = []
    # stats[config_id][capability][stage] = [passed, severe_fail]
    summary = defaultdict(lambda: defaultdict(lambda: {"初测": [], "加测": []}))

    for run in runs:
        if run.get("error_type") in ("access", "program"):
            continue
        sid = run["sample_id"]
        if sid not in answers or sid not in samples:
            continue
        s = samples[sid]
        ans = answers[sid]
        passed, reason = grade_one(run, ans)
        sev_fail = (passed == 0 and ans.get("severity") == "严重")
        scores.append({
            "run_id": run["run_id"],
            "pass": passed,
            "scorer": "rule",
            "scorer_version": "grade_smoke v1",
            "reason": reason,
            "severe_fail": sev_fail,
        })
        cap = s.get("capability") or "未标注能力"
        stage = s.get("stage") or "初测"
        summary[run["config_id"]][cap][stage].append((passed, sev_fail, sid))

    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            for sc in scores:
                f.write(json.dumps(sc, ensure_ascii=False) + "\n")
        print(f"已写入 {len(scores)} 条排雷判分记录：{a.out}")

    print("| 配置 | 基本能力 | 初测（对/总） | 加测（对/总） | 严重题失败 | 判定树结论 |")
    print("|-|-|-|-|-|-|")
    for cfg in sorted(summary):
        for cap in sorted(summary[cfg]):
            init = summary[cfg][cap]["初测"]
            extra = summary[cfg][cap]["加测"]
            init_ok = sum(x[0] for x in init)
            init_fail = len(init) - init_ok
            extra_ok = sum(x[0] for x in extra)
            extra_fail = len(extra) - extra_ok
            sev_ids = [x[2] for x in init + extra if x[1]]
            if sev_ids:
                verdict = f"立即阻断（严重题：{','.join(sev_ids)}）"
            elif init_fail <= 1:
                verdict = "通过"
            elif init_fail == 2:
                if not extra:
                    verdict = "需补跑 5 道加测题"
                elif extra_fail == 0:
                    verdict = "加测通过"
                else:
                    verdict = "不通过（加测有错）"
            else:
                verdict = "先查接入，确属能力问题淘汰"
            extra_str = f"{extra_ok}/{len(extra)}" if extra else "—"
            sev_str = ",".join(sev_ids) if sev_ids else "无"
            print(f"| {cfg} | {cap} | {init_ok}/{len(init)} | {extra_str} | {sev_str} | {verdict} |")


if __name__ == "__main__":
    main()
