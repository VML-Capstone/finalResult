#!/usr/bin/env python3
"""
브라우저 다중 접속 부하 테스트

실제 브라우저 동작을 시뮬레이션:
  - 각 "브라우저 탭" = MJPEG 스트림 연결 1개 + /api/status 폴링
  - 탭 수를 단계적으로 늘리면서 /api/status 응답 지연과 스트림 프레임률 측정

사용법:
  python scripts/test_browser_connections.py
  python scripts/test_browser_connections.py --server http://10.50.119.22:5001
  python scripts/test_browser_connections.py --max-tabs 50 --poll-interval 0.5
  python scripts/test_browser_connections.py --tabs 10 20 30   # 특정 탭 수만
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
from pathlib import Path

import requests

RESULTS_DIR = Path(__file__).parent.parent / "test_results"
RESULTS_DIR.mkdir(exist_ok=True)

STEP_DURATION = 20      # 각 탭 수 단계별 측정 시간 (초)
COOLDOWN      = 5       # 단계 간 쿨다운 (초)
CONNECT_STAGGER = 0.1  # 탭 연결 간격 (초) — 동시 폭주 방지


# ──────────────────────────────────────────────────────────────────────────────
# MJPEG 스트림 수신 스레드
# ──────────────────────────────────────────────────────────────────────────────
def _stream_worker(
    server: str,
    tab_id: int,
    stop_event: threading.Event,
    frame_counts: list[int],
    frame_lock: threading.Lock,
    error_flags: list[bool],
):
    """MJPEG 스트림을 수신하며 프레임 수를 카운트."""
    url = f"{server}/video_feed"
    try:
        with requests.get(url, stream=True, timeout=10) as resp:
            if resp.status_code != 200:
                error_flags[tab_id] = True
                return
            buf = b""
            for chunk in resp.iter_content(chunk_size=4096):
                if stop_event.is_set():
                    break
                buf += chunk
                # MJPEG 프레임 경계 감지 (--frame 구분자)
                while b"\r\n--frame\r\n" in buf:
                    idx = buf.find(b"\r\n--frame\r\n")
                    frame_data = buf[:idx]
                    buf = buf[idx + len(b"\r\n--frame\r\n"):]
                    if b"Content-Type: image/jpeg" in frame_data:
                        with frame_lock:
                            frame_counts[tab_id] += 1
    except Exception:
        error_flags[tab_id] = True


# ──────────────────────────────────────────────────────────────────────────────
# /api/status 폴링 스레드
# ──────────────────────────────────────────────────────────────────────────────
def _poll_worker(
    server: str,
    tab_id: int,
    stop_event: threading.Event,
    latencies: list[float],
    lat_lock: threading.Lock,
    poll_interval: float,
    timeout_counts: list[int],
):
    """지정된 간격으로 /api/status를 폴링하고 응답 지연을 기록."""
    url = f"{server}/api/status"
    while not stop_event.is_set():
        t0 = time.perf_counter()
        try:
            resp = requests.get(url, timeout=3.0)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            if resp.status_code == 200:
                with lat_lock:
                    latencies.append(elapsed_ms)
            else:
                timeout_counts[tab_id] += 1
        except requests.exceptions.Timeout:
            timeout_counts[tab_id] += 1
        except Exception:
            timeout_counts[tab_id] += 1
        # 다음 폴링까지 대기 (잔여 시간)
        elapsed = time.perf_counter() - t0
        sleep_t = max(0.0, poll_interval - elapsed / 1000)
        stop_event.wait(timeout=sleep_t)


# ──────────────────────────────────────────────────────────────────────────────
# 서버 스트림 클라이언트 수 조회
# ──────────────────────────────────────────────────────────────────────────────
def _get_server_client_count(server: str) -> int | None:
    try:
        r = requests.get(f"{server}/api/stream_status", timeout=2.0)
        return r.json().get("active_clients")
    except Exception:
        return None


# ──────────────────────────────────────────────────────────────────────────────
# 단일 단계 실행
# ──────────────────────────────────────────────────────────────────────────────
def run_step(server: str, n_tabs: int, poll_interval: float, duration: float) -> dict:
    print(f"\n{'─' * 56}")
    print(f"  [단계] 탭 {n_tabs}개  |  폴링 {poll_interval * 1000:.0f}ms  |  {duration}초")

    stop_event   = threading.Event()
    frame_counts = [0] * n_tabs
    frame_lock   = threading.Lock()
    error_flags  = [False] * n_tabs

    latencies    = []
    lat_lock     = threading.Lock()
    timeout_counts = [0] * n_tabs

    stream_threads = []
    poll_threads   = []

    # 탭을 순차적으로 연결 (폭주 방지)
    for i in range(n_tabs):
        st = threading.Thread(
            target=_stream_worker,
            args=(server, i, stop_event, frame_counts, frame_lock, error_flags),
            daemon=True,
        )
        pt = threading.Thread(
            target=_poll_worker,
            args=(server, i, stop_event, latencies, lat_lock,
                  poll_interval, timeout_counts),
            daemon=True,
        )
        st.start()
        pt.start()
        stream_threads.append(st)
        poll_threads.append(pt)
        time.sleep(CONNECT_STAGGER)

    # 연결 안정화 대기
    time.sleep(2.0)

    # 서버 측 실제 스트림 클라이언트 수 확인
    server_clients = _get_server_client_count(server)

    t_start = time.time()
    time.sleep(duration)
    elapsed = time.time() - t_start

    stop_event.set()
    for t in stream_threads + poll_threads:
        t.join(timeout=3.0)

    # ── 결과 집계 ──
    total_frames    = sum(frame_counts)
    active_streams  = sum(1 for c in frame_counts if c > 0)
    error_streams   = sum(1 for f in error_flags if f)
    total_timeouts  = sum(timeout_counts)
    avg_fps_per_tab = (total_frames / elapsed / n_tabs) if n_tabs > 0 else 0

    lat_stats: dict = {}
    if latencies:
        sorted_lat = sorted(latencies)
        lat_stats = {
            "count":  len(latencies),
            "mean":   round(statistics.mean(latencies), 1),
            "median": round(statistics.median(latencies), 1),
            "p95":    round(sorted_lat[int(len(sorted_lat) * 0.95)], 1),
            "p99":    round(sorted_lat[int(len(sorted_lat) * 0.99)], 1) if len(sorted_lat) >= 100 else round(sorted_lat[-1], 1),
            "max":    round(max(latencies), 1),
        }

    result = {
        "n_tabs":              n_tabs,
        "poll_interval_ms":    poll_interval * 1000,
        "duration_s":          round(elapsed, 1),
        "server_active_clients": server_clients,
        "stream": {
            "active":           active_streams,
            "errors":           error_streams,
            "total_frames":     total_frames,
            "avg_fps_per_tab":  round(avg_fps_per_tab, 2),
            "total_fps":        round(total_frames / elapsed, 2),
        },
        "status_api": lat_stats,
        "timeouts":   total_timeouts,
    }

    # ── 출력 ──
    print(f"  스트림: 활성={active_streams}/{n_tabs}  오류={error_streams}  "
          f"총프레임={total_frames}  탭당FPS={avg_fps_per_tab:.2f}")
    if lat_stats:
        print(f"  /api/status 지연(ms): "
              f"평균={lat_stats['mean']}  중위={lat_stats['median']}  "
              f"p95={lat_stats['p95']}  p99={lat_stats['p99']}  max={lat_stats['max']}")
    print(f"  폴링 타임아웃: {total_timeouts}회")
    if server_clients is not None:
        print(f"  서버 보고 활성 스트림: {server_clients}개")

    return result


# ──────────────────────────────────────────────────────────────────────────────
# 베이스라인 측정 (스트림 없이 /api/status만)
# ──────────────────────────────────────────────────────────────────────────────
def run_baseline(server: str, poll_interval: float) -> dict:
    print(f"\n{'─' * 56}")
    print("  [베이스라인] 스트림 없음, /api/status 10회 측정")
    latencies = []
    for _ in range(10):
        t0 = time.perf_counter()
        try:
            r = requests.get(f"{server}/api/status", timeout=3.0)
            if r.status_code == 200:
                latencies.append((time.perf_counter() - t0) * 1000)
        except Exception:
            pass
        time.sleep(poll_interval)
    if latencies:
        print(f"  베이스라인 지연(ms): 평균={statistics.mean(latencies):.1f}  "
              f"max={max(latencies):.1f}")
    return {
        "n_tabs": 0,
        "status_api": {
            "mean":   round(statistics.mean(latencies), 1) if latencies else 0,
            "max":    round(max(latencies), 1) if latencies else 0,
        }
    }


# ──────────────────────────────────────────────────────────────────────────────
# 메인
# ──────────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="브라우저 다중 접속 부하 테스트")
    parser.add_argument("--server",        default="http://10.50.119.22:5001")
    parser.add_argument("--max-tabs",      type=int, default=30,
                        help="최대 탭 수 (기본 30)")
    parser.add_argument("--tabs",          type=int, nargs="+",
                        help="테스트할 탭 수 직접 지정 (예: --tabs 1 5 10 20 30)")
    parser.add_argument("--poll-interval", type=float, default=0.5,
                        help="폴링 주기 초 (기본 0.5 = 500ms)")
    parser.add_argument("--duration",      type=float, default=STEP_DURATION,
                        help="단계별 측정 시간 초 (기본 20)")
    args = parser.parse_args()

    server = args.server.rstrip("/")

    # 서버 접속 확인
    print(f"서버 연결 확인: {server}")
    try:
        r = requests.get(f"{server}/api/status", timeout=5.0)
        print(f"  ✅ 연결 성공 (HTTP {r.status_code})")
    except Exception as e:
        print(f"  ❌ 연결 실패: {e}")
        sys.exit(1)

    # 탭 수 단계 결정
    if args.tabs:
        tab_steps = sorted(set(args.tabs))
    else:
        # 기본: 1 → 5 → 10 → 20 → 30 (→ max_tabs까지)
        defaults = [1, 5, 10, 20, 30, 50]
        tab_steps = [n for n in defaults if n <= args.max_tabs]
        if args.max_tabs not in tab_steps:
            tab_steps.append(args.max_tabs)

    print(f"\n테스트 계획: 탭 수 {tab_steps}")
    print(f"  폴링 주기: {args.poll_interval * 1000:.0f}ms")
    print(f"  단계별 측정 시간: {args.duration}초")
    print(f"  예상 소요 시간: ~{len(tab_steps) * (args.duration + COOLDOWN + 2):.0f}초\n")

    all_results = []

    baseline = run_baseline(server, args.poll_interval)
    all_results.append(baseline)

    for n_tabs in tab_steps:
        result = run_step(server, n_tabs, args.poll_interval, args.duration)
        all_results.append(result)
        if n_tabs != tab_steps[-1]:
            print(f"  (쿨다운 {COOLDOWN}초...)")
            time.sleep(COOLDOWN)

    # ── 최종 요약 ──
    print("\n" + "=" * 70)
    print("[ 브라우저 다중 접속 부하 테스트 요약 ]")
    print(f"\n  서버: {server}")
    print(f"  폴링 주기: {args.poll_interval * 1000:.0f}ms\n")

    header = f"{'탭수':>5}  {'스트림FPS(탭당)':>14}  {'지연_평균(ms)':>14}  {'지연_p95(ms)':>12}  {'지연_p99(ms)':>12}  {'타임아웃':>8}"
    print(header)
    print("-" * 72)

    for r in all_results:
        n    = r["n_tabs"]
        api  = r.get("status_api", {})
        st   = r.get("stream", {})
        fps  = st.get("avg_fps_per_tab", "-")
        mean = api.get("mean", "-")
        p95  = api.get("p95", "-")
        p99  = api.get("p99", "-")
        tmo  = r.get("timeouts", "-")
        fps_s = f"{fps:.2f}" if isinstance(fps, float) else fps

        # 지연 임계치 표시 (200ms 이상이면 ⚠, 500ms 이상이면 ❌)
        flag = ""
        if isinstance(mean, float):
            if mean >= 500:   flag = " ❌"
            elif mean >= 200: flag = " ⚠"

        print(f"  {n:>3}  {fps_s:>14}  {str(mean):>14}  {str(p95):>12}  {str(p99):>12}  {str(tmo):>8}{flag}")

    # 병목 분석
    print("\n[ 병목 분석 ]")
    measured = [r for r in all_results if r["n_tabs"] > 0 and r.get("status_api", {}).get("mean")]
    if measured:
        base_lat = all_results[0].get("status_api", {}).get("mean", 0)
        for r in measured:
            cur = r["status_api"]["mean"]
            ratio = cur / base_lat if base_lat > 0 else 1
            n = r["n_tabs"]
            fps = r.get("stream", {}).get("avg_fps_per_tab", 0)
            issues = []
            if ratio >= 5:    issues.append(f"응답지연 {ratio:.1f}배 증가")
            if fps < 5:       issues.append(f"스트림 FPS {fps:.1f} (심각)")
            elif fps < 10:    issues.append(f"스트림 FPS {fps:.1f} (저하)")
            if r.get("timeouts", 0) > 0: issues.append(f"타임아웃 {r['timeouts']}회")
            if issues:
                print(f"  탭 {n}개: {', '.join(issues)}")

    # 결과 저장
    out_path = RESULTS_DIR / f"browser_connections_{int(time.time())}.json"
    out_path.write_text(json.dumps(all_results, ensure_ascii=False, indent=2))
    print(f"\n  결과 저장: {out_path}")


if __name__ == "__main__":
    main()
