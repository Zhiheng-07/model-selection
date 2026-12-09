#!/usr/bin/env python3
"""校验三层 JSON 事实源、执行防误继承合并、生成 catalog.json 与 site/index.html（纯 Python 3.8+ 标准库）。"""
import argparse
import copy
import datetime
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from schema_validate import validate_document


def _load_json_with_raw(path):
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()
    return json.loads(raw), raw


def _canonical_json(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _expected_model_filename(model_id):
    return model_id.replace("/", "-").replace("@", "--") + ".json"


def _check_date_freshness(date_str, label, today, stale_days, warn_list, err_list, fail_on_stale):
    try:
        dt = datetime.date.fromisoformat(date_str)
    except ValueError:
        err_list.append(f"{label}: invalid ISO date {date_str!r}")
        return
    age = (today - dt).days
    if age > stale_days:
        msg = f"{label}: checked_at={date_str} 已超 {age} 天（阈值 {stale_days} 天）"
        if fail_on_stale:
            err_list.append(msg)
        else:
            warn_list.append(msg)


def _merge_model(m, ch, filings_map, errors):
    cid = m["channel_id"]
    hmode = m["hosting_mode"]

    if hmode == "third_party_direct":
        if "data_terms" not in m or "sla" not in m:
            errors.append(f"{m['id']}: third_party_direct 必须自带 data_terms 与 sla，禁止继承渠道")
            return None
        data_terms = copy.deepcopy(m["data_terms"])
        sla = copy.deepcopy(m["sla"])
        dt_source = "model"
        sla_source = "model"
    else:
        if "data_terms" in m:
            data_terms = copy.deepcopy(m["data_terms"])
            dt_source = "model"
        else:
            data_terms = copy.deepcopy(ch["default_data_terms"])
            dt_source = "channel"
        if "sla" in m:
            sla = copy.deepcopy(m["sla"])
            sla_source = "model"
        else:
            sla = copy.deepcopy(ch["default_sla"])
            sla_source = "channel"

    data_terms["_source"] = dt_source
    sla["_source"] = sla_source

    base_url_override = m.get("base_url_override")
    effective_base_url = base_url_override if base_url_override else ch["base_url"]
    base_url_source = "model" if base_url_override else "channel"
    effective_call_model = m.get("call_model_override") or m["model"]

    filing_ref = m.get("filing_ref")
    filing_obj = copy.deepcopy(filings_map[filing_ref]) if filing_ref else None

    merged = copy.deepcopy(m)
    merged["data_terms"] = data_terms
    merged["sla"] = sla
    merged["filing"] = filing_obj
    merged["effective_base_url"] = effective_base_url
    merged["effective_call_model"] = effective_call_model
    merged["channel_meta"] = {
        "channel_id": ch["channel_id"],
        "channel_name": ch["channel_name"],
        "operator": ch["operator"],
        "region": ch["region"],
        "pool": ch["pool"],
        "openai_compatible": ch["openai_compatible"],
        "api_key_env": ch["api_key_env"],
        "region_restrictions": ch["region_restrictions"],
        "onboarding": copy.deepcopy(ch["onboarding"]),
        "contracting": copy.deepcopy(ch.get("contracting")),
        "workspace_base_url_template": ch.get("workspace_base_url_template"),
    }
    merged["_field_sources"] = {
        "base_url": base_url_source,
        "data_terms": dt_source,
        "sla": sla_source,
    }
    return merged


def build_and_check(root, site_dir, fmt=False, strict=False, fail_on_stale=False, no_site=False):
    root = os.path.abspath(root)
    errors = []
    warnings = []
    today = datetime.date.today()

    schema_dir = os.path.join(root, "schema")
    filing_schema, _ = _load_json_with_raw(os.path.join(schema_dir, "filing.schema.json"))
    channel_schema, _ = _load_json_with_raw(os.path.join(schema_dir, "channel.schema.json"))
    model_schema, _ = _load_json_with_raw(os.path.join(schema_dir, "model.schema.json"))

    def _process_file(path, schema, is_model=False):
        data, raw = _load_json_with_raw(path)
        canon = _canonical_json(data)
        if fmt and raw != canon:
            with open(path, "w", encoding="utf-8") as f:
                f.write(canon)
        elif strict and raw != canon:
            errors.append(f"{os.path.relpath(path, root)}: 格式未规范化（请运行 build_and_check.py --fmt）")
        for err in validate_document(data, schema, check_intervals=is_model):
            errors.append(f"{os.path.relpath(path, root)}: {err}")
        return data

    # 1. Filings
    filings_path = os.path.join(root, "filings.json")
    if not os.path.exists(filings_path):
        errors.append("缺少 filings.json")
        return errors, warnings, None
    filings_doc = _process_file(filings_path, filing_schema)
    filings_map = filings_doc.get("filings") or {}
    for fkey, fval in filings_map.items():
        if not fval.get("sources"):
            errors.append(f"filings.{fkey}: sources 不能为空")
        _check_date_freshness(fval["checked_at"], f"filings.{fkey}", today, 60, warnings, errors, fail_on_stale)

    # 2. Channels
    channels_dir = os.path.join(root, "channels")
    channels_map = {}
    if not os.path.isdir(channels_dir):
        errors.append("缺少 channels/ 目录")
    else:
        for fname in sorted(os.listdir(channels_dir)):
            if not fname.endswith(".json"):
                continue
            fpath = os.path.join(channels_dir, fname)
            ch = _process_file(fpath, channel_schema)
            cid = ch.get("channel_id", "")
            if fname != f"{cid}.json":
                errors.append(f"channels/{fname}: 文件名与 channel_id={cid!r} 不一致")
            if cid in channels_map:
                errors.append(f"channels/{fname}: 重复的 channel_id={cid!r}")
            channels_map[cid] = ch
            _check_date_freshness(ch["checked_at"], f"channel:{cid}", today, 60, warnings, errors, fail_on_stale)

    # 3. Models
    models_dir = os.path.join(root, "models")
    raw_models = []
    seen_ids = set()
    if not os.path.isdir(models_dir):
        errors.append("缺少 models/ 目录")
    else:
        for fname in sorted(os.listdir(models_dir)):
            if not fname.endswith(".json"):
                continue
            fpath = os.path.join(models_dir, fname)
            m = _process_file(fpath, model_schema, is_model=True)
            mid = m.get("id", "")
            expected_name = _expected_model_filename(mid)
            if fname != expected_name:
                errors.append(f"models/{fname}: 文件名应为 {expected_name}（对应 id={mid!r}）")
            if mid in seen_ids:
                errors.append(f"models/{fname}: 重复的模型 id={mid!r}")
            seen_ids.add(mid)
            cid = m.get("channel_id")
            if cid not in channels_map:
                errors.append(f"{mid}: 未知 channel_id={cid!r}")
            fref = m.get("filing_ref")
            if fref is not None and fref not in filings_map:
                errors.append(f"{mid}: 未知 filing_ref={fref!r}")
            _check_date_freshness(m["checked_at"], f"model:{mid}", today, 60, warnings, errors, fail_on_stale)
            raw_models.append(m)

    if errors:
        return errors, warnings, None

    # 4. Merge into catalog.json
    merged_models = []
    for m in sorted(raw_models, key=lambda x: x["id"]):
        merged = _merge_model(m, channels_map[m["channel_id"]], filings_map, errors)
        if merged is not None:
            merged_models.append(merged)

    if errors:
        return errors, warnings, None

    catalog = {
        "schema_version": "2.0",
        "generated_at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "counts": {
            "filings": len(filings_map),
            "channels": len(channels_map),
            "models": len(merged_models),
        },
        "filings": filings_map,
        "channels": {k: channels_map[k] for k in sorted(channels_map)},
        "models": merged_models,
    }

    catalog_path = os.path.join(root, "catalog.json")
    with open(catalog_path, "w", encoding="utf-8") as f:
        f.write(_canonical_json(catalog))

    if not no_site:
        tpl_path = os.path.join(site_dir, "template.html")
        if not os.path.exists(tpl_path):
            errors.append(f"找不到看板模板：{tpl_path}")
            return errors, warnings, catalog
        with open(tpl_path, "r", encoding="utf-8") as f:
            tpl = f.read()
        placeholder = "/*__CATALOG_JSON__*/null"
        if placeholder not in tpl:
            errors.append(f"{tpl_path} 缺少数据占位符 {placeholder}")
            return errors, warnings, catalog
        safe_json = json.dumps(catalog, ensure_ascii=False).replace("</", "<\\/")
        out_html = tpl.replace(placeholder, safe_json, 1)
        os.makedirs(site_dir, exist_ok=True)
        out_path = os.path.join(site_dir, "index.html")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(out_html)

    return errors, warnings, catalog


def main():
    default_root = os.path.normpath(os.path.join(SCRIPT_DIR, ".."))
    default_site = os.path.normpath(os.path.join(default_root, "..", "site"))

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=default_root, help="model-library 目录路径")
    ap.add_argument("--site-dir", default=default_site, help="看板目录路径（含 template.html）")
    ap.add_argument("--fmt", action="store_true", help="统一规范化源文件 JSON 排版（2 空格缩进）")
    ap.add_argument("--strict", action="store_true", help="严格模式：格式不符即失败")
    ap.add_argument("--fail-on-stale", action="store_true", help="超过 60 天未核查视为失败")
    ap.add_argument("--no-site", action="store_true", help="仅生成 catalog.json，不渲染 site/index.html")
    args = ap.parse_args()

    errors, warnings, catalog = build_and_check(
        args.root,
        args.site_dir,
        fmt=args.fmt,
        strict=args.strict,
        fail_on_stale=args.fail_on_stale,
        no_site=args.no_site,
    )
    for w in warnings:
        print(f"[WARN] {w}", file=sys.stderr)
    if errors:
        for e in errors:
            print(f"[ERROR] {e}", file=sys.stderr)
        sys.exit(1)

    c = catalog["counts"]
    site_msg = "（已跳过看板渲染）" if args.no_site else f" → {os.path.join(args.site_dir, 'index.html')}"
    print(f"OK: 校验并合并 {c['filings']} 条备案 / {c['channels']} 个渠道 / {c['models']} 条模型 → catalog.json{site_msg}")


if __name__ == "__main__":
    main()
