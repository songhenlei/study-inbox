r"""Study Inbox 可复现性能基准脚本（冷启动 / API 延迟 / 页面切换 / 同步并行与耗时拆解）。

用法：
  # 标准离线基准（临时端口 + 临时库副本，不动正式 8789 与 server/tasks.sqlite3）
  python tests/bench_perf.py

  # 附带真实平台同步耗时测量（同样使用临时库副本与临时端口）
  python tests/bench_perf.py --live-sync

  # 输出 JSON 以便前后对比
  python tests/bench_perf.py --json <repo-external-tmp>\orders\bench-before.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.store import Store


def _percentile(samples: list[float], p: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def _make_temp_db(tmp_dir: Path) -> tuple[Path, dict[str, int]]:
    src = ROOT / "server" / "tasks.sqlite3"
    dst = tmp_dir / "bench.sqlite3"
    if src.is_file():
        shutil.copy2(src, dst)
    else:
        Store(dst)
    with sqlite3.connect(dst) as conn:
        counts = {
            "tasks": conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],
            "online_courses": conn.execute("SELECT COUNT(*) FROM online_courses").fetchone()[0],
            "course_scores": conn.execute("SELECT COUNT(*) FROM course_scores").fetchone()[0],
            "timetable": conn.execute("SELECT COUNT(*) FROM timetable").fetchone()[0],
        }
    return dst, counts


def bench_python_and_store_overhead(db_path: Path) -> dict[str, float]:
    """拆解纯 Python 启动、SQLite 读取与 JSON 序列化耗时（供 Rust 重写评估用）。"""
    py = sys.executable

    # 1) 纯 Python 解释器冷启动（空 -c pass）
    t0 = time.perf_counter()
    subprocess.run([py, "-c", "pass"], capture_output=True, check=True)
    py_empty_ms = (time.perf_counter() - t0) * 1000

    # 2) start.cmd 当前前置 find_spec 检查耗时
    t0 = time.perf_counter()
    subprocess.run(
        [
            py,
            "-c",
            "import sys; from importlib.util import find_spec; "
            "sys.exit(sys.version_info < (3, 10) or any(find_spec(mod) is None for mod in "
            "'fastapi uvicorn requests playwright.sync_api pymupdf httpx pytest'.split()))",
        ],
        capture_output=True,
        check=True,
    )
    find_spec_ms = (time.perf_counter() - t0) * 1000

    # 3) start.cmd 临时目录写检查耗时
    t0 = time.perf_counter()
    subprocess.run(
        [py, "-c", "import os, tempfile; tempfile.TemporaryFile(dir=os.environ.get('TEMP')).close()"],
        capture_output=True,
        check=True,
    )
    tmp_check_ms = (time.perf_counter() - t0) * 1000

    # 4) 纯 SQLite Store.list() + json.dumps 耗时（50 次中位数）
    st = Store(db_path)
    store_samples = []
    for _ in range(50):
        ts = time.perf_counter()
        rows = st.list()
        _ = json.dumps(rows, ensure_ascii=False)
        store_samples.append((time.perf_counter() - ts) * 1000)

    return {
        "python_empty_ms": round(py_empty_ms, 1),
        "start_cmd_find_spec_ms": round(find_spec_ms, 1),
        "start_cmd_tmp_check_ms": round(tmp_check_ms, 1),
        "store_list_json_p50_ms": round(_percentile(store_samples, 50), 3),
        "store_list_json_p95_ms": round(_percentile(store_samples, 95), 3),
    }


def start_temp_server(db_path: Path, port: int) -> tuple[subprocess.Popen, float]:
    """通过 server.launch 冷启动临时服务，测量进程启动到 /api/health 返回 200 的耗时。"""
    env = os.environ.copy()
    env["STUDY_INBOX_DB"] = str(db_path)
    env.pop("STUDY_INBOX_LAN", None)
    env.pop("STUDY_INBOX_DEMO", None)

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-m", "server.launch", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    sess = requests.Session()
    sess.trust_env = False
    try:
        while time.perf_counter() - t0 < 20.0:
            if proc.poll() is not None:
                raise RuntimeError(f"server exited early ({proc.returncode})")
            try:
                r = sess.get(f"{base}/api/health", timeout=0.5)
                if r.status_code == 200:
                    return proc, round((time.perf_counter() - t0) * 1000, 1)
            except requests.RequestException:
                pass
            time.sleep(0.02)
        raise RuntimeError("server startup timeout")
    finally:
        sess.close()


def bench_api_latencies(base: str, iterations: int = 40) -> dict[str, dict[str, float]]:
    endpoints = [
        "/api/health",
        "/api/tasks",
        "/api/online-courses",
        "/api/grades",
        "/api/timetable",
        "/api/calendar",
        "/api/adapters",
    ]
    sess = requests.Session()
    sess.trust_env = False
    out: dict[str, dict[str, float]] = {}
    try:
        # 预热 2 次
        for ep in endpoints:
            for _ in range(2):
                sess.get(base + ep, timeout=5)
        for ep in endpoints:
            samples: list[float] = []
            payload_bytes = 0
            for _ in range(iterations):
                t0 = time.perf_counter()
                r = sess.get(base + ep, timeout=5)
                dt = (time.perf_counter() - t0) * 1000
                assert r.status_code == 200, f"{ep} -> {r.status_code}"
                samples.append(dt)
                payload_bytes = len(r.content)
            out[ep] = {
                "p50_ms": round(_percentile(samples, 50), 2),
                "p95_ms": round(_percentile(samples, 95), 2),
                "mean_ms": round(statistics.mean(samples), 2),
                "bytes": payload_bytes,
            }
    finally:
        sess.close()
    return out


def bench_browser_ux(base: str) -> dict[str, float]:
    """用 Playwright 测量冷首屏、缓存首屏及各 Tab 切换耗时。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True, args=["--no-proxy-server"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        try:
            # 1) 无 localStorage 缓存冷导航 → 卡片或空态可见 + 次级角标加载完
            t0 = time.perf_counter()
            page.goto(f"{base}/web/", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_selector("#inbox .card, #inbox .state-panel", timeout=15000)
            cold_first_card_ms = (time.perf_counter() - t0) * 1000
            page.wait_for_function("() => document.querySelector('#data-source')?.textContent !== '加载中…'", timeout=10000)
            cold_ready_ms = (time.perf_counter() - t0) * 1000

            # 2) 有 localStorage 缓存二次打开 → 缓存卡片可见
            t0 = time.perf_counter()
            page.goto(f"{base}/web/", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_selector("#inbox .card, #inbox .state-panel", timeout=15000)
            warm_cached_card_ms = (time.perf_counter() - t0) * 1000
            page.wait_for_function("() => document.querySelector('#data-source')?.textContent !== '加载中…'", timeout=10000)

            # 3) Tab 切换耗时
            tabs = {}
            for tab_name, sel in [
                ("exam", "#inbox .card, #inbox .state-panel"),
                ("course", "#inbox .online-course-card, #inbox .state-panel"),
                ("timetable", "#tt-page:not([hidden])"),
                ("grades", "#inbox .grade-card, #inbox .state-panel"),
                ("homework", "#inbox .card, #inbox .state-panel"),
            ]:
                t0 = time.perf_counter()
                page.locator(f'.side-item[data-tab="{tab_name}"]').click()
                page.wait_for_selector(sel, timeout=10000)
                tabs[f"switch_to_{tab_name}_ms"] = round((time.perf_counter() - t0) * 1000, 1)

            return {
                "cold_first_card_ms": round(cold_first_card_ms, 1),
                "cold_ready_ms": round(cold_ready_ms, 1),
                "warm_cached_card_ms": round(warm_cached_card_ms, 1),
                **tabs,
            }
        finally:
            browser.close()


def bench_sync_concurrency_mock(base: str) -> dict[str, float]:
    """验证 /api/sync/{p} 在同一服务端进程内是否真正跨平台并行（仅看响应状态，不改正式库）。"""
    # 读 adapters 列表確認已登录平台
    sess = requests.Session()
    sess.trust_env = False
    try:
        adapters = sess.get(f"{base}/api/adapters", timeout=5).json()
        logged = [a["platform"] for a in adapters if a.get("logged_in")]
    finally:
        sess.close()
    return {"logged_in_count": len(logged)}


def bench_live_sync(base: str) -> dict[str, object]:
    """对已登录平台先分别单跑、再并发跑「全部同步」，输出精确单平台耗时与并发墙钟耗时。"""
    sess = requests.Session()
    sess.trust_env = False
    try:
        adapters = sess.get(f"{base}/api/adapters", timeout=5).json()
        logged = [a["platform"] for a in adapters if a.get("logged_in")]
    finally:
        sess.close()

    def run_one(plat: str) -> dict[str, object]:
        s = requests.Session()
        s.trust_env = False
        t0 = time.perf_counter()
        try:
            r = s.post(f"{base}/api/sync/{plat}", headers={"Origin": base}, timeout=180)
            dt = round(time.perf_counter() - t0, 2)
            return {"platform": plat, "status": r.status_code, "sec": dt, "body": r.text[:120]}
        except requests.RequestException as exc:
            dt = round(time.perf_counter() - t0, 2)
            return {"platform": plat, "status": 0, "sec": dt, "body": str(exc)[:120]}
        finally:
            s.close()

    per_platform = [run_one(p) for p in logged]
    serial_sum = round(sum(x["sec"] for x in per_platform), 2)

    t_par = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, len(logged))) as pool:
        par_results = list(pool.map(run_one, logged))
    parallel_wall = round(time.perf_counter() - t_par, 2)

    return {
        "platforms": logged,
        "per_platform": per_platform,
        "serial_sum_sec": serial_sum,
        "parallel_wall_sec": parallel_wall,
        "parallel_results": par_results,
    }


def print_table(report: dict) -> None:
    print("\n================ Study Inbox Performance Benchmark ================")
    print(f"DB rows: {report['db_counts']}")
    ov = report["overhead"]
    print("\n[1] Startup & Python Overhead")
    print(f"  Python empty spawn          : {ov['python_empty_ms']} ms")
    print(f"  start.cmd find_spec check   : {ov['start_cmd_find_spec_ms']} ms")
    print(f"  start.cmd tmp write check   : {ov['start_cmd_tmp_check_ms']} ms")
    print(f"  server.launch -> /api/health: {report['server_cold_start_ms']} ms")
    print(f"  Store.list() + JSON p50/p95 : {ov['store_list_json_p50_ms']} / {ov['store_list_json_p95_ms']} ms")

    ux = report["browser_ux"]
    print("\n[2] Browser UX (Playwright Edge 1440x900)")
    for k, v in ux.items():
        print(f"  {k:<28}: {v} ms")

    print("\n[3] API Latency (40 runs)")
    print(f"  {'Endpoint':<24} {'p50(ms)':>9} {'p95(ms)':>9} {'mean(ms)':>9} {'bytes':>9}")
    for ep, m in report["api"].items():
        print(f"  {ep:<24} {m['p50_ms']:>9.2f} {m['p95_ms']:>9.2f} {m['mean_ms']:>9.2f} {m['bytes']:>9d}")

    if "live_sync" in report:
        ls = report["live_sync"]
        print("\n[4] Live Sync (per-platform vs parallel)")
        for r in ls["per_platform"]:
            print(f"  single {r['platform']:<10}: {r['sec']:>6.2f}s  HTTP {r['status']}  {r['body']}")
        print(f"  serial sum    : {ls['serial_sum_sec']}s")
        print(f"  parallel wall : {ls['parallel_wall_sec']}s")


def main() -> int:
    ap = argparse.ArgumentParser(description="Study Inbox performance benchmark")
    ap.add_argument("--port", type=int, default=18811)
    ap.add_argument("--iterations", type=int, default=40)
    ap.add_argument("--live-sync", action="store_true", help="also measure real platform sync timings on temp DB")
    ap.add_argument("--json", dest="json_out", default="")
    args = ap.parse_args()

    cache_tmp = ROOT / ".cache" / "tmp"
    cache_tmp.mkdir(parents=True, exist_ok=True)
    os.environ["TMP"] = os.environ["TEMP"] = str(cache_tmp)
    tempfile.tempdir = str(cache_tmp)

    with tempfile.TemporaryDirectory(dir=cache_tmp, prefix="bench-", ignore_cleanup_errors=True) as td:
        tmp_dir = Path(td)
        db_path, db_counts = _make_temp_db(tmp_dir)
        overhead = bench_python_and_store_overhead(db_path)
        proc, cold_start_ms = start_temp_server(db_path, args.port)
        base = f"http://127.0.0.1:{args.port}"
        try:
            api_metrics = bench_api_latencies(base, iterations=args.iterations)
            ux_metrics = bench_browser_ux(base)
            report: dict[str, object] = {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "db_counts": db_counts,
                "overhead": overhead,
                "server_cold_start_ms": cold_start_ms,
                "api": api_metrics,
                "browser_ux": ux_metrics,
            }
            if args.live_sync:
                report["live_sync"] = bench_live_sync(base)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

    print_table(report)
    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved JSON -> {out_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
