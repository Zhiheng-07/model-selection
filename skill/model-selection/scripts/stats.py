#!/usr/bin/env python3
"""模型选型统计小工具（只用标准库，Python 3.8+）。

子命令：
  interval   k/n 的比例和 95% Wilson 区间
  upper      观察到 k 次失误时，失误率的单侧置信上界（精确二项）
  samplesize 要以给定置信度说明失误率不超过 rate，允许 k 次失误时至少需要多少道独立题
  table      打印常用红线题量速查表
  summarize  从题目、运行、判分记录汇总单个调用点各配置的指标（统一有效重复口径 + 事件组区间 + TTFT/P50/P95 + 实测单次成功费用与相对参照% + JSON 导出）
  pair       两个配置逐题配对比较（甲对乙错、乙对甲错、错题重合、精确 McNemar）
  binary     二分类类指标（漏判率、误收率／错放率、误拦率），区间按事件组计算

记录格式见 references/记录格式.md。用 -h 看各子命令参数。
"""
import argparse
import json
import math
import random
import sys
from collections import defaultdict

Z95 = 1.959963984540054


# ---------- 基础统计 ----------

def wilson(k, n, z=Z95):
    if n == 0:
        return None, None, None
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return p, max(0.0, center - half), min(1.0, center + half)


def _binom_cdf(k, n, p):
    """P(X <= k)，X ~ Bin(n, p)。"""
    if p <= 0:
        return 1.0
    if p >= 1:
        return 1.0 if k >= n else 0.0
    total = 0.0
    lp, lq = math.log(p), math.log1p(-p)
    for i in range(0, k + 1):
        total += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
    return min(1.0, total)


def cp_upper(k, n, conf=0.95):
    """观察到 k 次失误（n 次独立试验）时失误率的单侧 Clopper-Pearson 上界。"""
    if n == 0:
        return 1.0
    if k >= n:
        return 1.0
    alpha = 1 - conf
    lo, hi = k / n, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if _binom_cdf(k, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def samplesize(rate, k=0, conf=0.95, n_max=200000):
    n = k + 1
    while n <= n_max:
        if cp_upper(k, n, conf) <= rate:
            return n
        n += 1
    return None


def cluster_bootstrap(groups, iters=2000, seed=20261203):
    """groups: {组: [逐题得分(0~1), ...]}。返回 (均值, 下界, 上界)，按组重抽样。"""
    keys = list(groups)
    if not keys:
        return None, None, None
    tot = sum(sum(v) for v in groups.values())
    cnt = sum(len(v) for v in groups.values())
    point = tot / cnt
    if len(keys) < 2:
        return point, None, None
    rng = random.Random(seed)
    stats = []
    for _ in range(iters):
        s = c = 0.0
        for _ in keys:
            g = groups[keys[rng.randrange(len(keys))]]
            s += sum(g)
            c += len(g)
        stats.append(s / c)
    stats.sort()
    return point, stats[int(0.025 * iters)], stats[int(0.975 * iters) - 1]


def pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def percentile(values, q):
    if not values:
        return None
    v = sorted(values)
    idx = max(0, math.ceil(q * len(v)) - 1)
    return v[idx]


def fmt_sec(ms):
    return "—" if ms is None else f"{ms / 1000:.2f}s"


# ---------- 读记录 ----------

def read_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                sys.exit(f"{path} 第 {i} 行不是合法 JSON：{e}")
    return rows


def read_many(paths):
    rows = []
    for p in paths:
        rows.extend(read_jsonl(p))
    return rows


def load(args):
    samples = {s["sample_id"]: s for s in read_many(args.samples)}
    runs = read_many(args.runs)
    scores = {s["run_id"]: s for s in read_many(args.scores)}
    return samples, runs, scores


EXCLUDE_ERRORS = {"access", "program"}  # 我方接入或程序错误：不算模型的错，修好重跑


def collect(samples, runs, scores, node=None, sets=None):
    """返回 {config_id: {sample_id: [run 记录(带 _pass)...]}}, excluded, unscored。"""
    data = defaultdict(lambda: defaultdict(list))
    excluded = defaultdict(int)
    unscored = defaultdict(int)
    for r in runs:
        if node and r.get("node") != node:
            continue
        s = samples.get(r["sample_id"])
        if s is None:
            sys.exit(f"运行记录 {r.get('run_id')} 的 sample_id={r['sample_id']} 在题目文件里找不到")
        if sets and s.get("set") not in sets:
            continue
        cfg = r["config_id"]
        if r.get("error_type") in EXCLUDE_ERRORS:
            excluded[cfg] += 1
            continue
        sc = scores.get(r["run_id"])
        if r.get("status", "ok") != "ok":
            passed = 0  # 服务端报错、超时：记 0
        elif sc is None:
            unscored[cfg] += 1
            continue
        else:
            passed = 1 if sc.get("pass") in (1, True, "1", "true", "True") else 0
        rec = dict(r)
        rec["_pass"] = passed
        data[cfg][r["sample_id"]].append(rec)
    return data, excluded, unscored


# ---------- 子命令 ----------

def cmd_interval(a):
    p, lo, hi = wilson(a.k, a.n)
    print(f"{a.k}/{a.n} = {pct(p)}，95% 区间 {pct(lo)} ~ {pct(hi)}（Wilson，假定各题独立）")


def cmd_upper(a):
    u = cp_upper(a.k, a.n, a.conf)
    print(f"{a.n} 道独立题中失误 {a.k} 次：失误率 {int(a.conf * 100)}% 单侧上界 = {pct(u)}")


def cmd_samplesize(a):
    n = samplesize(a.rate, a.k, a.conf)
    print(f"要以 {int(a.conf * 100)}% 置信度说明失误率 ≤ {a.rate * 100:g}%，允许 {a.k} 次失误：至少 {n} 道独立题")


def cmd_table(a):
    rates = [0.10, 0.05, 0.03, 0.02, 0.01]
    print(f"红线题量速查（{int(a.conf * 100)}% 单侧置信度，独立题数）")
    print("| 失误率上限 | 0 次失误 | 1 次失误 | 2 次失误 |")
    print("|-|-|-|-|")
    for r in rates:
        cells = [str(samplesize(r, k, a.conf)) for k in (0, 1, 2)]
        print(f"| ≤{r * 100:g}% | " + " | ".join(cells) + " |")


def cmd_summarize(a):
    samples, runs, scores = load(a)
    sets = set(a.sets.split(",")) if a.sets else None
    data, excluded, unscored = collect(samples, runs, scores, a.node, sets)
    if not data:
        sys.exit("没有符合条件的运行记录")

    rows = []
    uneven_warns = []
    for cfg in sorted(data):
        per_q = data[cfg]
        calls = sum(len(v) for v in per_q.values())
        passes = sum(r["_pass"] for v in per_q.values() for r in v)
        rep_counts = sorted({len(v) for v in per_q.values()})
        if len(rep_counts) > 1:
            uneven_warns.append(f"{cfg}：各题有效重复次数不一致（范围 {rep_counts[0]}~{rep_counts[-1]}），请补齐排除的运行记录")

        groups = defaultdict(list)
        all_pass = any_pass = 0
        for sid, rs in per_q.items():
            g = samples[sid].get("group") or sid
            groups[g].append(sum(r["_pass"] for r in rs) / len(rs))
            if all(r["_pass"] for r in rs):
                all_pass += 1
            if any(r["_pass"] for r in rs):
                any_pass += 1

        # 点估计与 95% 区间统一采用按题均分→按事件组重抽样口径，保证点估计始终落在区间内
        q_point, lo, hi = cluster_bootstrap(groups)
        nq = len(per_q)
        full_rep = all_pass / nq if nq else None
        cond = (all_pass / any_pass) if any_pass else None

        allruns = [r for v in per_q.values() for r in v]
        ok_lat = [r["latency_ms"] for r in allruns if r.get("status", "ok") == "ok" and r.get("latency_ms") is not None]
        ok_ttft = [r["ttft_ms"] for r in allruns if r.get("status", "ok") == "ok" and r.get("ttft_ms") is not None]
        bad = sum(1 for r in allruns if r.get("status", "ok") != "ok")
        on_time = None
        if a.deadline_ms:
            on_time = sum(
                1 for r in allruns
                if r.get("status", "ok") == "ok" and r.get("latency_ms") is not None and r["latency_ms"] <= a.deadline_ms
            ) / calls

        total_cost = sum((r.get("cost") or 0.0) for r in allruns)
        cost_per_success = (total_cost / passes) if passes else None
        cost_per_call = (total_cost / calls) if calls else None

        rows.append({
            "config_id": cfg,
            "questions": nq,
            "groups": len(groups),
            "calls": calls,
            "passes": passes,
            "raw_call_pass_rate": passes / calls if calls else None,
            "quality": q_point,
            "ci_low": lo,
            "ci_high": hi,
            "full_repeat_pass": full_rep,
            "cond_stability": cond,
            "ttft_p50_ms": percentile(ok_ttft, 0.50),
            "ttft_p95_ms": percentile(ok_ttft, 0.95),
            "latency_p50_ms": percentile(ok_lat, 0.50),
            "latency_p95_ms": percentile(ok_lat, 0.95),
            "on_time_rate": on_time,
            "error_rate": bad / calls if calls else None,
            "total_cost": total_cost,
            "cost_per_call": cost_per_call,
            "cost_per_success": cost_per_success,
            "rel_to_ref": None,
            "rep_counts": rep_counts,
        })

    ref_cps = None
    if a.ref:
        for row in rows:
            if row["config_id"] == a.ref:
                ref_cps = row["cost_per_success"]
                break
        if ref_cps is None:
            uneven_warns.append(f"参照配置 {a.ref} 未找到或无成功记录，无法计算相对参照费用占比")
        elif ref_cps > 0:
            for row in rows:
                if row["cost_per_success"] is not None:
                    row["rel_to_ref"] = row["cost_per_success"] / ref_cps

    print(f"调用点：{a.node or '全部'}　集合：{a.sets or '全部'}" + (f"　参照：{a.ref}" if a.ref else ""))
    print("| 配置 | 独立题/组 | 有效调用 | 质量（统一口径） | 95% 区间（事件组） | 重复全过 / 条件稳定 | TTFT（P50/P95） | 耗时（P50/P95） | 按时完成率 | 超时报错率 | 实测单次成功费 | 相对参照 |")
    print("|-|-|-|-|-|-|-|-|-|-|-|-|")
    for r in rows:
        ci = f"{pct(r['ci_low'])} ~ {pct(r['ci_high'])}" if r["ci_low"] is not None else "事件组不足 2"
        ttft_s = f"{fmt_sec(r['ttft_p50_ms'])}/{fmt_sec(r['ttft_p95_ms'])}" if r["ttft_p50_ms"] is not None else "—"
        lat_s = f"{fmt_sec(r['latency_p50_ms'])}/{fmt_sec(r['latency_p95_ms'])}"
        cps_s = "不可计算" if r["cost_per_success"] is None else f"{r['cost_per_success']:.4f}"
        rel_s = pct(r["rel_to_ref"]) if a.ref else "—"
        ot_s = pct(r["on_time_rate"]) if a.deadline_ms else "未给时限"
        print(
            f"| {r['config_id']} | {r['questions']}/{r['groups']} | {r['calls']} ({r['passes']}过) | "
            f"{pct(r['quality'])} | {ci} | {pct(r['full_repeat_pass'])} / {pct(r['cond_stability'])} | "
            f"{ttft_s} | {lat_s} | {ot_s} | {pct(r['error_rate'])} | {cps_s} | {rel_s} |"
        )

    notes = list(uneven_warns)
    for cfg, n in excluded.items():
        notes.append(f"{cfg}：排除 {n} 次我方接入或程序错误，应修好后补跑")
    for cfg, n in unscored.items():
        notes.append(f"{cfg}：{n} 次运行尚未判分，未计入")
    for n in notes:
        print("注：" + n)
    print("注：质量点估计与 95% 区间均采用统一按题均分→按事件组重抽样（2000 次，固定种子），超时与服务端报错记 0。")
    print("注：实测单次成功费＝总费用 ÷ 判分通过调用数（含失败、重试、缓存与思考），单位同运行记录。")

    if a.json:
        payload = {
            "node": a.node or "全部",
            "sets": a.sets or "全部",
            "deadline_ms": a.deadline_ms,
            "ref_config_id": a.ref,
            "configs": rows,
            "notes": notes,
        }
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"已导出结构化统计 JSON：{a.json}")


def per_question_pass(per_q):
    """逐题：多数运行通过算通过。"""
    return {sid: (sum(r["_pass"] for r in rs) / len(rs) >= 0.5) for sid, rs in per_q.items()}


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = 2 * _binom_cdf(k, n, 0.5)
    return min(1.0, p)


def cmd_pair(a):
    samples, runs, scores = load(a)
    sets = set(a.sets.split(",")) if a.sets else None
    data, _, _ = collect(samples, runs, scores, a.node, sets)
    for cfg in (a.a, a.b):
        if cfg not in data:
            sys.exit(f"找不到配置 {cfg} 的记录")
    pa, pb = per_question_pass(data[a.a]), per_question_pass(data[a.b])
    common = sorted(set(pa) & set(pb))
    both = sum(1 for s in common if pa[s] and pb[s])
    a_only = [s for s in common if pa[s] and not pb[s]]
    b_only = [s for s in common if pb[s] and not pa[s]]
    neither = [s for s in common if not pa[s] and not pb[s]]
    print(f"共同题 {len(common)} 道（逐题多数运行通过算对）")
    print(f"都对 {both}；{a.a} 对 {a.b} 错 {len(a_only)}；{a.b} 对 {a.a} 错 {len(b_only)}；都错 {len(neither)}")
    wrong_a = len(b_only) + len(neither)
    wrong_b = len(a_only) + len(neither)
    if wrong_a and wrong_b:
        print(f"错题重合：都错 {len(neither)} 道，占 {a.a} 错题的 {pct(len(neither) / wrong_a)}、占 {a.b} 错题的 {pct(len(neither) / wrong_b)}（越低越适合互为备用）")
    print(f"精确 McNemar 双侧 p = {mcnemar_exact(len(a_only), len(b_only)):.3f}（未按事件组修正，同组题多时仅作参考）")
    if a.list:
        print(f"{a.a} 对 {a.b} 错：" + ", ".join(a_only))
        print(f"{a.b} 对 {a.a} 错：" + ", ".join(b_only))
        print("都错：" + ", ".join(neither))


def cmd_binary(a):
    rows = read_many(a.input)
    by_cfg = defaultdict(list)
    for r in rows:
        by_cfg[r.get("config_id", "-")].append(r)
    print("| 配置 | 正例数 | 漏判率（正例判负） | 95% 区间 | 负例数 | 误判率（负例判正） | 95% 区间 |")
    print("|-|-|-|-|-|-|-|")
    for cfg in sorted(by_cfg):
        pos = defaultdict(list)
        neg = defaultdict(list)
        for r in by_cfg[cfg]:
            truth = bool(r["truth"])
            pred = bool(r["pred"])
            g = r.get("group") or r.get("sample_id")
            if truth:
                pos[g].append(0.0 if pred else 1.0)
            else:
                neg[g].append(1.0 if pred else 0.0)

        def fmt(groups):
            n = sum(len(v) for v in groups.values())
            if n == 0:
                return "0", "—", "—"
            p, lo, hi = cluster_bootstrap(groups)
            if lo is None:
                k = int(round(sum(sum(v) for v in groups.values())))
                _, lo, hi = wilson(k, n)
            return str(n), pct(p), f"{pct(lo)} ~ {pct(hi)}"

        pn, pr, pci = fmt(pos)
        nn, nr, nci = fmt(neg)
        print(f"| {cfg} | {pn} | {pr} | {pci} | {nn} | {nr} | {nci} |")
    print("注：正例含义由调用点决定。初判/全文判别：正例＝真相关，漏判率＝误丢率。审核：正例＝应拦件，漏判率＝错放率，误判率＝误拦率。")
    print("注：区间按事件组重抽样；只有 1 个事件组时退回 Wilson 区间。")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("interval"); p.add_argument("k", type=int); p.add_argument("n", type=int); p.set_defaults(f=cmd_interval)
    p = sub.add_parser("upper"); p.add_argument("k", type=int); p.add_argument("n", type=int); p.add_argument("--conf", type=float, default=0.95); p.set_defaults(f=cmd_upper)
    p = sub.add_parser("samplesize"); p.add_argument("--rate", type=float, required=True, help="失误率上限，如 0.02"); p.add_argument("--k", type=int, default=0, help="允许的失误次数"); p.add_argument("--conf", type=float, default=0.95); p.set_defaults(f=cmd_samplesize)
    p = sub.add_parser("table"); p.add_argument("--conf", type=float, default=0.95); p.set_defaults(f=cmd_table)

    for name, fn in (("summarize", cmd_summarize), ("pair", cmd_pair)):
        p = sub.add_parser(name)
        p.add_argument("--samples", nargs="+", required=True, help="题目文件（jsonl，可多个）")
        p.add_argument("--runs", nargs="+", required=True, help="运行记录（jsonl，可多个）")
        p.add_argument("--scores", nargs="+", required=True, help="判分记录（jsonl，可多个）")
        p.add_argument("--node", help="只看这个调用点")
        p.add_argument("--sets", help="只看这些集合，逗号分隔，如 考试,难例")
        if name == "summarize":
            p.add_argument("--deadline-ms", type=int, help="按时完成的时限（毫秒）")
            p.add_argument("--ref", help="参照模型 config_id，用于计算相对参照费用占比")
            p.add_argument("--json", help="导出结构化统计 JSON 路径（供 render_report.py 使用）")
        else:
            p.add_argument("--a", required=True); p.add_argument("--b", required=True); p.add_argument("--list", action="store_true", help="列出分歧题号")
        p.set_defaults(f=fn)

    p = sub.add_parser("binary"); p.add_argument("input", nargs="+", help="jsonl：每行 sample_id、group、config_id、truth、pred"); p.set_defaults(f=cmd_binary)

    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
