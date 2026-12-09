#!/usr/bin/env python3
"""双池官网巡检脚本（Actions 与国内本机兜底共用一套代码，纯 Python 3.8+ 标准库）。

特性：
  - 按 pool (core / extended / all) 分频巡检 channels/*.json 的 watch_urls
  - 三态结果严格分流：changed（实质变更）/ fetch_failed（抓取失败，绝不误报变更）/ stale（超期未核查）
  - 可选 --check-models-api：仅当环境变量存在对应 Key 时对比 /v1/models
  - 支持 --offline 离线审校模式（仅做正则校验、超期统计与基线结构检查）
  - 生成单篇滚动 Issue Markdown 报告，快照存入指定 snapshot-dir（不污染 main 分支）
"""
import argparse
import datetime
import difflib
import json
import os
import re
import ssl
import urllib.error
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LIB_ROOT = os.path.normpath(os.path.join(SCRIPT_DIR, ".."))
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; ModelLibraryPatrol/2.0; +https://github.com/)",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
}


def extract_snippets(html_text, pattern, max_matches=40):
    """按渠道配置正则精确提取价格/型号片段（归一化空白、去重保序），避免整页噪声。"""
    compiled = re.compile(pattern)
    seen = set()
    out = []
    for m in compiled.finditer(html_text):
        snippet = re.sub(r"\s+", " ", m.group(0)).strip()
        if snippet and snippet not in seen:
            seen.add(snippet)
            out.append(snippet)
            if len(out) >= max_matches:
                break
    return out


def compare_snapshot(prev_snippets, new_snippets, max_diff_lines=20):
    """对比前后提取片段，返回 (is_changed, diff_lines)。首次无基线返回 False。"""
    if prev_snippets is None:
        return False, []
    if prev_snippets == new_snippets:
        return False, []
    diff = list(
        difflib.unified_diff(
            prev_snippets,
            new_snippets,
            fromfile="prev",
            tofile="curr",
            n=1,
            lineterm="",
        )
    )
    return True, diff[:max_diff_lines]


def _parse_checked_at(date_str):
    try:
        return datetime.date.fromisoformat(str(date_str))
    except ValueError:
        return None


def check_staleness(lib_root, stale_days=60, today=None):
    """检查 filings / channels / models 的 checked_at 是否超过 stale_days。"""
    if today is None:
        today = datetime.date.today()
    stale = []

    def _inspect(kind, entry_id, checked_at):
        dt = _parse_checked_at(checked_at)
        if dt is None:
            stale.append({"kind": kind, "id": entry_id, "checked_at": str(checked_at), "age_days": None})
            return
        age = (today - dt).days
        if age > stale_days:
            stale.append({"kind": kind, "id": entry_id, "checked_at": checked_at, "age_days": age})

    filings_path = os.path.join(lib_root, "filings.json")
    if os.path.exists(filings_path):
        with open(filings_path, "r", encoding="utf-8") as f:
            for fid, item in sorted((json.load(f).get("filings") or {}).items()):
                _inspect("filing", fid, item.get("checked_at"))

    for folder, kind in (("channels", "channel"), ("models", "model")):
        dpath = os.path.join(lib_root, folder)
        if not os.path.isdir(dpath):
            continue
        for fn in sorted(os.listdir(dpath)):
            if not fn.endswith(".json"):
                continue
            with open(os.path.join(dpath, fn), "r", encoding="utf-8") as f:
                item = json.load(f)
            eid = item.get("channel_id") if kind == "channel" else item.get("id", fn)
            _inspect(kind, eid, item.get("checked_at"))

    return stale


def fetch_url_text(url, timeout=15):
    """标准库 HTTP GET，返回 (ok, text_or_error)。"""
    req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            return True, raw.decode(charset, errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        return False, f"{type(exc).__name__}: {exc}"


def fetch_models_api(base_url, api_key, timeout=15):
    """可选增强信号：查询 {base_url}/models 并返回 (ok, sorted_model_ids_or_error)。"""
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": DEFAULT_HEADERS["User-Agent"],
        },
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        ids = sorted({str(x.get("id")) for x in (data.get("data") or []) if isinstance(x, dict) and x.get("id")})
        return True, ids
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def load_channels(lib_root, pool="all"):
    cdir = os.path.join(lib_root, "channels")
    out = []
    if not os.path.isdir(cdir):
        return out
    for fn in sorted(os.listdir(cdir)):
        if not fn.endswith(".json"):
            continue
        with open(os.path.join(cdir, fn), "r", encoding="utf-8") as f:
            ch = json.load(f)
        if pool != "all" and ch.get("pool") != pool:
            continue
        out.append(ch)
    return out


def _load_snapshot(snap_path):
    if not snap_path or not os.path.exists(snap_path):
        return {}
    with open(snap_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_snapshot(snap_path, data):
    if not snap_path:
        return
    os.makedirs(os.path.dirname(snap_path), exist_ok=True)
    with open(snap_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def run_patrol(
    lib_root=DEFAULT_LIB_ROOT,
    pool="all",
    stale_days=60,
    snapshot_dir=None,
    offline=False,
    check_models_api=False,
    timeout=15,
    today=None,
    fetcher=None,
):
    """执行一次巡检并返回结构化三态报告。"""
    if today is None:
        today = datetime.date.today()
    if fetcher is None:
        fetcher = fetch_url_text

    channels = load_channels(lib_root, pool=pool)
    snap_file = os.path.join(snapshot_dir, f"snapshots-{pool}.json") if snapshot_dir else None
    prev_store = _load_snapshot(snap_file)
    next_store = dict(prev_store)

    changed = []
    fetch_failed = []
    baseline_initialized = []
    unchanged = []
    models_api_diffs = []
    offline_audited = []

    for ch in channels:
        cid = ch["channel_id"]
        cname = ch["channel_name"]
        for idx, watch in enumerate(ch.get("watch_urls") or []):
            wname = watch["name"]
            url = watch["url"]
            rmode = watch.get("render_mode", "static")
            pattern = (watch.get("extract") or {}).get("pattern", "")
            key = f"{cid}::{idx}::{url}"

            try:
                re.compile(pattern)
            except re.error as exc:
                fetch_failed.append({
                    "channel_id": cid,
                    "channel_name": cname,
                    "watch_name": wname,
                    "url": url,
                    "reason": f"invalid_regex: {exc}",
                })
                continue

            if offline:
                offline_audited.append({"channel_id": cid, "watch_name": wname, "url": url})
                continue

            ok, payload = fetcher(url, timeout=timeout)
            if not ok:
                fetch_failed.append({
                    "channel_id": cid,
                    "channel_name": cname,
                    "watch_name": wname,
                    "url": url,
                    "reason": payload,
                })
                continue

            snippets = extract_snippets(payload, pattern)
            if not snippets:
                fetch_failed.append({
                    "channel_id": cid,
                    "channel_name": cname,
                    "watch_name": wname,
                    "url": url,
                    "reason": f"empty_extraction ({rmode} page; may require JS rendering or login gate)",
                })
                continue

            prev_snippets = prev_store.get(key)
            next_store[key] = snippets
            is_chg, diff_lines = compare_snapshot(prev_snippets, snippets)
            if prev_snippets is None:
                baseline_initialized.append({"channel_id": cid, "channel_name": cname, "watch_name": wname, "count": len(snippets)})
            elif is_chg:
                changed.append({
                    "channel_id": cid,
                    "channel_name": cname,
                    "watch_name": wname,
                    "url": url,
                    "diff": diff_lines,
                })
            else:
                unchanged.append({"channel_id": cid, "watch_name": wname})

        if check_models_api and not offline and ch.get("models_api_supported") and ch.get("base_url"):
            env_name = ch.get("api_key_env", "")
            api_key = os.environ.get(env_name, "").strip()
            if api_key:
                mkey = f"{cid}::models_api"
                ok, res = fetch_models_api(ch["base_url"], api_key, timeout=timeout)
                if ok:
                    prev_ids = set(prev_store.get(mkey) or [])
                    curr_ids = set(res)
                    next_store[mkey] = res
                    if mkey in prev_store and prev_ids != curr_ids:
                        models_api_diffs.append({
                            "channel_id": cid,
                            "added": sorted(curr_ids - prev_ids),
                            "removed": sorted(prev_ids - curr_ids),
                        })
                else:
                    fetch_failed.append({
                        "channel_id": cid,
                        "channel_name": cname,
                        "watch_name": "/v1/models",
                        "url": ch["base_url"].rstrip("/") + "/models",
                        "reason": res,
                    })

    if snap_file and not offline:
        _save_snapshot(snap_file, next_store)

    stale = check_staleness(lib_root, stale_days=stale_days, today=today)
    return {
        "run_date": today.isoformat(),
        "pool": pool,
        "offline": offline,
        "stale_days": stale_days,
        "channels_checked": len(channels),
        "changed": changed,
        "fetch_failed": fetch_failed,
        "stale": stale,
        "baseline_initialized": baseline_initialized,
        "unchanged_count": len(unchanged),
        "offline_audited_count": len(offline_audited),
        "models_api_diffs": models_api_diffs,
    }


def render_issue_markdown(report):
    """生成单一滚动巡检 Issue Markdown 正文。"""
    lines = [
        "# 国内模型候选库双池巡检看板",
        "",
        f"- **最近巡检**：`{report['run_date']}` · 范围 `{report['pool']}` · 模式 `{'offline' if report['offline'] else 'online'}`",
        f"- **覆盖渠道**：{report['channels_checked']} 家 · 超期阈值：{report['stale_days']} 天",
        "",
        "| 状态分类 | 数量 | 说明 |",
        "|---|---:|---|",
        f"| 1. 检测到实质变更 (`changed`) | {len(report['changed'])} | 提取片段与上次基线存在差异，须人工复核官网并更新 JSON |",
        f"| 2. 抓取失败 (`fetch_failed`) | {len(report['fetch_failed'])} | 风控 / 超时 / JS 动态页未命中，**不记为价格变化**，请本机兜底确认 |",
        f"| 3. 超期未核查 (`stale`) | {len(report['stale'])} | `checked_at` 超过 {report['stale_days']} 天 |",
        f"| 无变化 (`unchanged`) / 新建基线 | {report['unchanged_count']} / {len(report['baseline_initialized'])} | - |",
        "",
    ]

    if report["changed"]:
        lines.append("## 1. 检测到实质变更")
        for item in report["changed"]:
            lines.append(f"### `{item['channel_id']}` · {item['watch_name']}")
            lines.append(f"- 来源：{item['url']}")
            lines.append("```diff")
            lines.extend(item["diff"] or ["(changed)"])
            lines.append("```")
        lines.append("")

    if report["fetch_failed"]:
        lines.append("## 2. 抓取失败（待人工 / 国内本机兜底确认）")
        for item in report["fetch_failed"]:
            lines.append(f"- `{item['channel_id']}` ({item['watch_name']}): {item['url']} — `{item['reason']}`")
        lines.append("")

    if report["stale"]:
        lines.append(f"## 3. 超期未核查（>{report['stale_days']} 天）")
        for item in report["stale"]:
            lines.append(f"- `{item['kind']}` `{item['id']}` (checked_at: `{item['checked_at']}`, age: {item['age_days']}d)")
        lines.append("")

    if report["models_api_diffs"]:
        lines.append("## 4. 可选 `/v1/models` 列表变动")
        for d in report["models_api_diffs"]:
            lines.append(f"- `{d['channel_id']}`: 新增 `{d['added']}`, 移除 `{d['removed']}`")
        lines.append("")

    lines.extend([
        "## 本机兜底运行命令",
        "```bash",
        f"python3 model-library/scripts/weekly_patrol.py --pool {report['pool']} --snapshot-dir /tmp/patrol-snapshots --out-md /tmp/patrol-report.md",
        "```",
    ])
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="双池官网巡检（Core 周更 / Extended 双周·月）")
    ap.add_argument("--root", default=DEFAULT_LIB_ROOT)
    ap.add_argument("--pool", choices=["core", "extended", "all"], default="all")
    ap.add_argument("--stale-days", type=int, default=60)
    ap.add_argument("--snapshot-dir", default=None)
    ap.add_argument("--out-md", default=None)
    ap.add_argument("--out-json", default=None)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--check-models-api", action="store_true")
    ap.add_argument("--timeout", type=int, default=15)
    args = ap.parse_args()

    report = run_patrol(
        lib_root=args.root,
        pool=args.pool,
        stale_days=args.stale_days,
        snapshot_dir=args.snapshot_dir,
        offline=args.offline,
        check_models_api=args.check_models_api,
        timeout=args.timeout,
    )
    md = render_issue_markdown(report)
    if args.out_md:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_md)), exist_ok=True)
        with open(args.out_md, "w", encoding="utf-8") as f:
            f.write(md)
    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
            f.write("\n")

    print(
        f"PATROL[{report['pool']}]: channels={report['channels_checked']} "
        f"changed={len(report['changed'])} fetch_failed={len(report['fetch_failed'])} "
        f"stale={len(report['stale'])} unchanged={report['unchanged_count']}"
    )


if __name__ == "__main__":
    main()
