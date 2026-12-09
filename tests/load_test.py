"""压测：恒定到达率（默认 30 QPS）持续打流量，统计首次正确结果延迟。

用法：
  python -m tests.load_test --duration 300 --qps 30
  python -m tests.load_test --duration 20 --smoke        # 冒烟
延迟只统计返回正确（HTTP 200 且行数不超过页大小）的请求；
--verify-sample 会在压测后抽样与逐馆独查结果逐件比对。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import threading
import time
import urllib.request
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

P95_BUDGET_MS = 145
PAGE_SIZE = 7


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * pct
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] * (1 - frac) + ordered[high] * frac


def pin_client(skip_cores: int) -> None:
    if not hasattr(os, "sched_getaffinity"):
        return
    available = sorted(os.sched_getaffinity(0))
    chosen = available[skip_cores:]
    if chosen:
        os.sched_setaffinity(0, chosen)
        print(f"压测客户端绑定核心: {chosen}（服务端占用前 {skip_cores} 核）")


def http_get(url: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_load(base_url: str, qps: int, duration: int, seed: int) -> dict:
    rng = random.Random(seed)
    queries = http_get(f"{base_url}/api/queries")["queries"]
    meta = http_get(f"{base_url}/api/queries")["meta"]
    snapshots = meta["snapshot_ms"]

    total = qps * duration
    interval = 1.0 / qps
    latencies: list[float] = []
    errors = 0
    toggles = 0
    modes = {"parallel": 0, "sequential": 0}
    lock = threading.Lock()
    start_barrier = threading.Barrier(2)

    def worker() -> None:
        start_barrier.wait()
        origin = time.perf_counter()
        for i in range(total):
            scheduled = origin + i * interval
            wait = scheduled - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            query = rng.choice(queries)
            only_borrowable = rng.random() < 0.5
            if only_borrowable:
                with lock:
                    nonlocal_toggles[0] += 1
            # 在 30 天窗口内取受理时刻，保证资格快照路径被充分覆盖
            at_ms = rng.choice(snapshots)
            mode = "parallel" if rng.random() < 0.9 else "sequential"
            params = (
                f"q={urllib.parse.quote(query)}&only_borrowable={str(only_borrowable).lower()}"
                f"&page=1&page_size={PAGE_SIZE}&at={at_ms}&mode={mode}"
            )
            t0 = time.perf_counter()
            try:
                data = http_get(f"{base_url}/api/search?{params}")
                elapsed = (time.perf_counter() - t0) * 1000
                correct = (
                    data["total_hits"] <= PAGE_SIZE
                    and data["total_matched"] >= data["total_hits"]
                    and data["only_borrowable"] == only_borrowable
                )
                if not correct:
                    raise ValueError("响应内容校验失败")
                with lock:
                    latencies.append(elapsed)
                    modes[mode] += 1
            except Exception:
                with lock:
                    nonlocal_errors[0] += 1

    # 用列表模拟闭包计数器（兼容 worker 内的写法）
    nonlocal_toggles = [0]
    nonlocal_errors = [0]
    th = threading.Thread(target=worker)
    th.start()
    start_barrier.wait()
    th.join()

    toggles = nonlocal_toggles[0]
    errors = nonlocal_errors[0]
    return {
        "requested": total,
        "correct": len(latencies),
        "errors": errors,
        "toggle_requests": toggles,
        "modes": modes,
        "latencies": latencies,
    }


def verify_sample(base_url: str, sample: int, seed: int) -> None:
    rng = random.Random(seed + 1)
    queries = http_get(f"{base_url}/api/queries")["queries"]
    meta = http_get(f"{base_url}/api/queries")["meta"]
    print(f"\n抽样正确性核对（{sample} 个请求：并行 vs 逐馆独查）...")
    for i in range(sample):
        query = rng.choice(queries)
        only = rng.random() < 0.5
        at_ms = rng.choice(meta["snapshot_ms"])
        common = f"q={urllib.parse.quote(query)}&only_borrowable={str(only).lower()}&at={at_ms}"
        par = http_get(f"{base_url}/api/search?{common}&mode=parallel")
        seq = http_get(f"{base_url}/api/search?{common}&mode=sequential")
        par_ids = [r["item_id"] for r in par["rows"]]
        seq_ids = [r["item_id"] for r in seq["rows"]]
        assert par_ids == seq_ids, f"第 {i} 个样本并行/逐馆结果不一致: {query}"
        assert par["total_matched"] == seq["total_matched"]
        if only:
            assert all(r["borrowable"] for r in par["rows"]), f"过滤失效: {query}"
        assert par["total_hits"] <= PAGE_SIZE
    print(f"  全部 {sample} 个样本一致，过滤与前七规则均成立。")


def main() -> None:
    parser = argparse.ArgumentParser(description="跨馆检索压测")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--qps", type=int, default=30)
    parser.add_argument("--duration", type=int, default=300)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--verify-sample", type=int, default=40)
    parser.add_argument("--skip-cores", type=int, default=4, help="服务端占用的核心数，客户端避开它们")
    parser.add_argument("--smoke", action="store_true", help="冒烟模式：20 秒短测")
    parser.add_argument("--no-pin", action="store_true")
    args = parser.parse_args()
    if args.smoke:
        args.duration = 20
        args.verify_sample = 10

    if not args.no_pin:
        pin_client(args.skip_cores)

    http_get(f"{args.base_url}/api/health")
    print(
        f"开始压测：{args.qps} QPS × {args.duration}s = {args.qps * args.duration} 请求，"
        f"资格开关随机切换，P95 预算 {P95_BUDGET_MS} ms\n"
    )
    result = run_load(args.base_url, args.qps, args.duration, args.seed)
    lat = result["latencies"]

    print("=" * 64)
    print(f"请求总数 {result['requested']}  正确 {result['correct']}  失败 {result['errors']}")
    print(f"含“只看可外借”切换的请求 {result['toggle_requests']}  "
          f"模式分布 {result['modes']}")
    if lat:
        print(f"延迟 ms  min={min(lat):.2f}  mean={statistics.mean(lat):.2f}  "
              f"p50={percentile(lat, .50):.2f}  p95={percentile(lat, .95):.2f}  "
              f"p99={percentile(lat, .99):.2f}  max={max(lat):.2f}")
    p95 = percentile(lat, .95)
    print("=" * 64)

    if args.verify_sample:
        verify_sample(args.base_url, args.verify_sample, args.seed)

    if result["errors"]:
        print(f"\n结论：存在 {result['errors']} 个失败请求，不达标。")
        sys.exit(1)
    if p95 > P95_BUDGET_MS:
        print(f"\n结论：P95={p95:.2f}ms 超过预算 {P95_BUDGET_MS}ms，不达标。")
        sys.exit(1)
    print(f"\n结论：P95={p95:.2f}ms ≤ {P95_BUDGET_MS}ms，无失败请求，达标。")


if __name__ == "__main__":
    main()
