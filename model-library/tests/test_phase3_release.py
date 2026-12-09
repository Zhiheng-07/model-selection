#!/usr/bin/env python3
"""Phase 3 端到端验证：双池巡检脚本三态分流测试 + 白名单公开仓导出安全性与自洽测试。"""
import datetime
import json
import os
import subprocess
import sys
import tempfile

LIB_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
REPO_ROOT = os.path.normpath(os.path.join(LIB_ROOT, ".."))
SCRIPTS_DIR = os.path.join(LIB_ROOT, "scripts")
sys.path.insert(0, SCRIPTS_DIR)

import weekly_patrol


def test_offline_patrol_all():
    res = weekly_patrol.run_patrol(
        lib_root=LIB_ROOT,
        pool="all",
        stale_days=60,
        offline=True,
        today=datetime.date(2026, 12, 9),
    )
    assert res["channels_checked"] == 15, f"expected 15 channels, got {res['channels_checked']}"
    assert len(res["fetch_failed"]) == 0, f"invalid regex or failed offline check: {res['fetch_failed']}"
    assert len(res["stale"]) == 0, f"unexpected stale items: {res['stale']}"
    assert res["offline_audited_count"] >= 15
    print(f"[PASS] weekly_patrol --offline 覆盖 {res['channels_checked']} 家渠道 ({res['offline_audited_count']} watch URLs), 0 超期 / 0 失败")


def test_patrol_three_state_triage():
    with tempfile.TemporaryDirectory() as tmpd:
        snap_dir = os.path.join(tmpd, "snaps")
        fake_lib = os.path.join(tmpd, "fake_lib")
        os.makedirs(os.path.join(fake_lib, "channels"))
        os.makedirs(os.path.join(fake_lib, "models"))

        with open(os.path.join(fake_lib, "filings.json"), "w", encoding="utf-8") as f:
            json.dump({
                "schema_version": "2.0",
                "filings": {
                    "stale-f": {"checked_at": "2026-09-01"},
                },
            }, f)

        ch_a = {
            "channel_id": "ch-ok",
            "channel_name": "OK Channel",
            "pool": "core",
            "watch_urls": [
                {"name": "p1", "url": "https://example.com/ok", "render_mode": "static", "extract": {"type": "regex", "pattern": "model-a:\\s*¥\\d+\\.\\d+"}}
            ],
            "checked_at": "2026-12-08",
        }
        ch_b = {
            "channel_id": "ch-fail",
            "channel_name": "Fail Channel",
            "pool": "core",
            "watch_urls": [
                {"name": "p2", "url": "https://example.com/fail", "render_mode": "static", "extract": {"type": "regex", "pattern": "price:\\s*¥\\d+"}}
            ],
            "checked_at": "2026-12-08",
        }
        with open(os.path.join(fake_lib, "channels", "ch-ok.json"), "w", encoding="utf-8") as f:
            json.dump(ch_a, f)
        with open(os.path.join(fake_lib, "channels", "ch-fail.json"), "w", encoding="utf-8") as f:
            json.dump(ch_b, f)

        def fake_fetcher_day1(url, timeout=15):
            if "ok" in url:
                return True, "<div>model-a: ¥2.0</div>"
            return False, "URLError: blocked"

        r1 = weekly_patrol.run_patrol(
            lib_root=fake_lib, pool="core", snapshot_dir=snap_dir, today=datetime.date(2026, 12, 8), fetcher=fake_fetcher_day1
        )
        assert len(r1["changed"]) == 0, "首次初始化基线不应误报为变更"
        assert len(r1["baseline_initialized"]) == 1
        assert len(r1["fetch_failed"]) == 1 and r1["fetch_failed"][0]["channel_id"] == "ch-fail"
        assert len(r1["stale"]) == 1 and r1["stale"][0]["id"] == "stale-f"

        def fake_fetcher_day2(url, timeout=15):
            if "ok" in url:
                return True, "<div>model-a: ¥1.5</div>"
            return True, "<html><body>JS shell empty</body></html>"

        r2 = weekly_patrol.run_patrol(
            lib_root=fake_lib, pool="core", snapshot_dir=snap_dir, today=datetime.date(2026, 12, 9), fetcher=fake_fetcher_day2
        )
        assert len(r2["changed"]) == 1 and r2["changed"][0]["channel_id"] == "ch-ok"
        assert any("-model-a: ¥2.0" in ln for ln in r2["changed"][0]["diff"])
        assert any("+model-a: ¥1.5" in ln for ln in r2["changed"][0]["diff"])
        assert len(r2["fetch_failed"]) == 1 and r2["fetch_failed"][0]["channel_id"] == "ch-fail"
        assert all(x["channel_id"] != "ch-fail" for x in r2["changed"]), "抓取失败绝不能记为变更"

        md = weekly_patrol.render_issue_markdown(r2)
        assert "检测到实质变更" in md and "抓取失败" in md and "超期未核查" in md
        assert "ch-ok" in md and "ch-fail" in md and "stale-f" in md
    print("[PASS] weekly_patrol 三态分流（changed / fetch_failed 不误报 / stale）单元测试通过")


def test_export_public_repo_if_workshop():
    team_dir = os.path.join(REPO_ROOT, "docs", "团队仓库")
    exporter = os.path.join(SCRIPTS_DIR, "export_public_repo.py")
    if not (os.path.isdir(team_dir) and os.path.isfile(exporter)):
        print("[SKIP] 当前运行于已导出公开仓布局，跳过 workshop export_public_repo 测试")
        return

    with tempfile.TemporaryDirectory() as tmpd:
        out_repo = os.path.join(tmpd, "public-model-selection")
        subprocess.run([sys.executable, exporter, "--out", out_repo, "--init-git"], check=True)

        assert os.path.isfile(os.path.join(out_repo, "README.md"))
        assert os.path.isfile(os.path.join(out_repo, ".gitignore"))
        assert os.path.isfile(os.path.join(out_repo, "site", "template.html"))
        assert not os.path.exists(os.path.join(out_repo, "site", "index.html")), "site/index.html 不得打入导出仓"
        assert not os.path.exists(os.path.join(out_repo, "docs")), "内部 docs/ 严禁打入导出仓"
        assert not os.path.exists(os.path.join(out_repo, "dist")), "dist/ 严禁打入导出仓"

        wf1 = os.path.join(out_repo, ".github", "workflows", "ci-deploy.yml")
        wf2 = os.path.join(out_repo, ".github", "workflows", "weekly-patrol.yml")
        assert os.path.isfile(wf1) and os.path.isfile(wf2)
        with open(wf2, "r", encoding="utf-8") as f:
            assert "pull_request_target" not in f.read(), "weekly-patrol.yml 严禁使用 pull_request_target"

        # 在导出的公开仓内验证 build + Phase 1 + pointer_check 全部自洽跑通
        subprocess.run(
            [sys.executable, os.path.join(out_repo, "model-library", "scripts", "build_and_check.py"), "--strict"],
            cwd=out_repo, check=True, stdout=subprocess.DEVNULL,
        )
        assert os.path.isfile(os.path.join(out_repo, "site", "index.html"))
        subprocess.run(
            [sys.executable, os.path.join(out_repo, "model-library", "tests", "test_phase1_e2e.py")],
            cwd=out_repo, check=True, stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            [sys.executable, os.path.join(out_repo, "skill", "model-selection", "scripts", "pointer_check.py"), os.path.join(out_repo, "skill", "model-selection")],
            cwd=out_repo, check=True, stdout=subprocess.DEVNULL,
        )
    print("[PASS] export_public_repo.py 白名单导出、禁区隔离、密钥扫描与导出仓全链路自洽校验通过")


def main():
    test_offline_patrol_all()
    test_patrol_three_state_triage()
    test_export_public_repo_if_workshop()
    print("Phase 3 全部发布与巡检验证通过！")


if __name__ == "__main__":
    main()
