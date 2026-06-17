"""
트래픽 부하 테스트 스크립트
다양한 인원 시나리오에서 FPS 처리량, 지연시간, 리소스 사용률 측정

사용법:
  python scripts/test_traffic.py                          # 모든 시나리오
  python scripts/test_traffic.py --scenario 10person      # 특정 시나리오
  python scripts/test_traffic.py --video test_videos/multi_person_walk.mp4
"""
import argparse
import json
import os
import statistics
import threading
import time
from pathlib import Path

import cv2
import psutil
import requests

SERVER    = "http://localhost:5001"
RESULTS_DIR = Path(__file__).parent.parent / "test_results"
RESULTS_DIR.mkdir(exist_ok=True)

# ── 테스트 시나리오 정의 ───────────────────────────────────────────────────────
SCENARIOS = [
    {"name": "1person_15fps",  "threads": 1,  "fps": 15.0, "duration": 30},
    {"name": "1person_30fps",  "threads": 1,  "fps": 30.0, "duration": 30},
    {"name": "5person_15fps",  "threads": 5,  "fps": 15.0, "duration": 30},
    {"name": "10person_15fps", "threads": 10, "fps": 15.0, "duration": 30},
    {"name": "20person_10fps", "threads": 20, "fps": 10.0, "duration": 30},
]


def make_dummy_frame(width=640, height=480) -> bytes:
    """테스트용 더미 JPEG 프레임 생성"""
    import numpy as np
    img = (np.random.randint(0, 256, (height, width, 3), dtype=np.uint8))
    _, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes()


def load_frames_from_video(video_path: Path, max_frames: int = 300) -> list[bytes]:
    """영상에서 프레임 미리 로드"""
    cap = cv2.VideoCapture(str(video_path))
    frames = []
    while len(frames) < max_frames:
        ret, frame = cap.read()
        if not ret:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ret, frame = cap.read()
            if not ret:
                break
        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        frames.append(buf.tobytes())
    cap.release()
    return frames


def _sender_thread(frames: list[bytes], fps: float, duration: float,
                   latencies: list, drop_count: list, stop_event: threading.Event,
                   thread_id: int):
    interval = 1.0 / fps
    frame_i  = 0
    n_frames  = len(frames)

    while not stop_event.is_set():
        t_start = time.time()
        jpeg = frames[frame_i % n_frames]
        frame_i += 1
        try:
            t_req = time.time()
            resp = requests.post(f"{SERVER}/push_frame", data=jpeg,
                                 headers={"Content-Type": "image/jpeg"}, timeout=2.0)
            t_end = time.time()
            latencies.append((t_end - t_req) * 1000)  # ms
        except requests.RequestException:
            drop_count[0] += 1

        elapsed = time.time() - t_start
        sleep_t = max(0.0, interval - elapsed)
        if sleep_t > 0:
            time.sleep(sleep_t)


def _resource_monitor(stop_event: threading.Event, samples: list, pid: int):
    proc = psutil.Process(pid)
    while not stop_event.is_set():
        try:
            cpu  = proc.cpu_percent(interval=None)
            mem  = proc.memory_info().rss / 1024 / 1024  # MB
            sys_cpu = psutil.cpu_percent(interval=None)
            samples.append({"cpu": cpu, "mem_mb": mem, "sys_cpu": sys_cpu})
        except Exception:
            pass
        time.sleep(1.0)


def _get_pipeline_pid() -> int | None:
    pid_file = Path(__file__).parent.parent / "pose_engine.pid"
    if pid_file.exists():
        try:
            return int(pid_file.read_text().strip())
        except Exception:
            pass
    # fallback: 프로세스 탐색
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmdline = " ".join(proc.info.get("cmdline") or [])
            if "unified_pipeline" in cmdline:
                return proc.pid
        except Exception:
            pass
    return None


def run_scenario(scenario: dict, frames: list[bytes]) -> dict:
    name     = scenario["name"]
    n_threads = scenario["threads"]
    fps      = scenario["fps"]
    duration = scenario["duration"]

    print(f"\n{'─'*50}")
    print(f"[시나리오] {name}")
    print(f"  스레드(카메라 시뮬) {n_threads}개 × {fps}fps × {duration}초")

    latencies  = []
    drop_count = [0]
    res_samples = []
    stop_event  = threading.Event()

    pipeline_pid = _get_pipeline_pid()
    if pipeline_pid:
        print(f"  파이프라인 PID: {pipeline_pid}")
        res_thread = threading.Thread(
            target=_resource_monitor,
            args=(stop_event, res_samples, pipeline_pid),
            daemon=True
        )
        res_thread.start()
    else:
        print("  [WARN] 파이프라인 PID 탐색 실패, 리소스 모니터링 불가")
        res_thread = None

    # 송신 스레드 시작
    senders = []
    t0 = time.time()
    for i in range(n_threads):
        t = threading.Thread(
            target=_sender_thread,
            args=(frames, fps, duration, latencies, drop_count, stop_event, i),
            daemon=True
        )
        t.start()
        senders.append(t)

    time.sleep(duration)
    stop_event.set()
    for t in senders:
        t.join(timeout=3.0)
    elapsed = time.time() - t0

    total_sent = len(latencies) + drop_count[0]
    drop_rate  = drop_count[0] / total_sent * 100 if total_sent > 0 else 0

    # E2E 상태 지연 측정
    e2e_latencies = []
    for _ in range(10):
        t1 = time.time()
        try:
            requests.get(f"{SERVER}/api/status", timeout=1.0)
        except Exception:
            pass
        e2e_latencies.append((time.time() - t1) * 1000)
        time.sleep(0.1)

    result = {
        "scenario": name,
        "threads": n_threads,
        "fps": fps,
        "duration": duration,
        "total_sent": total_sent,
        "drop_count": drop_count[0],
        "drop_rate_pct": round(drop_rate, 2),
        "actual_throughput_fps": round(total_sent / elapsed, 2),
        "latency_ms": {
            "mean": round(statistics.mean(latencies), 2) if latencies else 0,
            "median": round(statistics.median(latencies), 2) if latencies else 0,
            "p95": round(sorted(latencies)[int(len(latencies) * 0.95)], 2) if len(latencies) > 10 else 0,
            "max": round(max(latencies), 2) if latencies else 0,
        },
        "status_api_latency_ms": {
            "mean": round(statistics.mean(e2e_latencies), 2),
            "p95": round(sorted(e2e_latencies)[int(len(e2e_latencies) * 0.95)], 2),
        },
        "resource": {},
    }

    if res_samples:
        cpus = [s["cpu"] for s in res_samples]
        mems = [s["mem_mb"] for s in res_samples]
        sys_cpus = [s["sys_cpu"] for s in res_samples]
        result["resource"] = {
            "pipeline_cpu_mean": round(statistics.mean(cpus), 1),
            "pipeline_cpu_max": round(max(cpus), 1),
            "pipeline_mem_mb_mean": round(statistics.mean(mems), 1),
            "pipeline_mem_mb_max": round(max(mems), 1),
            "sys_cpu_mean": round(statistics.mean(sys_cpus), 1),
        }

    print(f"  총 전송: {total_sent}  드롭: {drop_count[0]} ({drop_rate:.1f}%)")
    print(f"  실제 처리량: {result['actual_throughput_fps']} fps")
    print(f"  지연(ms): 평균={result['latency_ms']['mean']}  "
          f"중위={result['latency_ms']['median']}  "
          f"p95={result['latency_ms']['p95']}")
    if result["resource"]:
        r = result["resource"]
        print(f"  CPU: 평균={r['pipeline_cpu_mean']}%  최대={r['pipeline_cpu_max']}%")
        print(f"  메모리: 평균={r['pipeline_mem_mb_mean']}MB  최대={r['pipeline_mem_mb_max']}MB")

    return result


def run_all(frames: list[bytes], scenario_name: str | None = None):
    targets = SCENARIOS
    if scenario_name:
        targets = [s for s in SCENARIOS if s["name"] == scenario_name]
        if not targets:
            print(f"[ERROR] 시나리오 '{scenario_name}' 없음. 가능한 값: {[s['name'] for s in SCENARIOS]}")
            return

    all_results = []
    for sc in targets:
        r = run_scenario(sc, frames)
        all_results.append(r)
        time.sleep(3.0)  # 시나리오 간 냉각

    out_path = RESULTS_DIR / f"traffic_{int(time.time())}.json"
    out_path.write_text(json.dumps(all_results, ensure_ascii=False, indent=2))

    print("\n" + "="*60)
    print("[ 트래픽 테스트 요약 ]")
    print(f"{'시나리오':<20} {'처리량(fps)':>12} {'드롭률':>8} {'지연_평균(ms)':>14} {'지연_p95(ms)':>12}")
    print("-" * 70)
    for r in all_results:
        print(f"{r['scenario']:<20} {r['actual_throughput_fps']:>12.1f} "
              f"{r['drop_rate_pct']:>7.1f}% "
              f"{r['latency_ms']['mean']:>14.1f} "
              f"{r['latency_ms']['p95']:>12.1f}")
    print(f"\n  결과 저장: {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="트래픽 부하 테스트")
    parser.add_argument("--scenario", type=str, help=f"시나리오 이름 ({[s['name'] for s in SCENARIOS]})")
    parser.add_argument("--video", type=str, help="테스트용 영상 경로 (없으면 더미 프레임 사용)")
    args = parser.parse_args()

    if args.video:
        vp = Path(args.video)
        print(f"영상 프리로드: {vp.name}")
        frames = load_frames_from_video(vp, max_frames=300)
        print(f"  {len(frames)}프레임 로드 완료")
    else:
        print("더미 프레임 생성 (640×480 랜덤 이미지)")
        frames = [make_dummy_frame() for _ in range(100)]

    run_all(frames, scenario_name=args.scenario)
