#!/usr/bin/env python3
"""
fall_clips 기반 멀티카메라 × 멀티객체 지연 테스트  (캡스톤 발표용)

실제 낙상 클립(fall_clips/*.mp4)을 여러 카메라에서 동시 전송하여
낙상 감지 E2E 지연 · HTTP 지연 · 프레임 유실률을 측정한다.

[아키텍처 제약]
  서버(/push_frame)는 latest_raw[0] 단일 버퍼에 덮어쓰기.
  멀티카메라 환경에서 카메라끼리 버퍼를 경쟁적으로 덮어써
  frame starvation이 발생할 수 있으며 이것이 측정 대상이다.

사용법:
  python scripts/test_fall_clips_latency.py                       # 전체 시나리오
  python scripts/test_fall_clips_latency.py --scenario 1cam_real  # 단일 시나리오
  python scripts/test_fall_clips_latency.py --dry-run             # 클립·시나리오 목록만 출력
  python scripts/test_fall_clips_latency.py --list                # 시나리오 목록
"""
from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
from pathlib import Path

import cv2
import psutil
import requests

SERVER      = "http://localhost:5001"
RESULTS_DIR = Path(__file__).parent.parent / "test_results"
CLIP_DIR    = Path(__file__).parent.parent / "fall_clips"
RESULTS_DIR.mkdir(exist_ok=True)

POLL_INTERVAL = 0.10   # /api/status 폴링 간격 (초)
REQ_TIMEOUT   = 2.0    # push_frame HTTP 타임아웃 (초)
FALL_TIMEOUT  = 90     # FALL!! 대기 최대 시간 (초, 전송 완료 후)
COOLDOWN_S    = 15     # 시나리오 간 쿨다운 (초)

# ── 시나리오 정의 ─────────────────────────────────────────────────────────────
SCENARIOS: list[dict] = [
    {
        "label":       "1cam_real",
        "n_cams":      1,
        "fps":         15,
        "loops":       3,
        "prefer_large": False,
        "desc":        "1카메라, 낙상 클립 1개 — 기준선",
    },
    {
        "label":       "2cam_real",
        "n_cams":      2,
        "fps":         15,
        "loops":       3,
        "prefer_large": False,
        "desc":        "2카메라, 서로 다른 낙상 클립 동시 전송",
    },
    {
        "label":       "4cam_real",
        "n_cams":      4,
        "fps":         15,
        "loops":       3,
        "prefer_large": False,
        "desc":        "4카메라, 낙상 클립 순환 할당",
    },
    {
        "label":       "4cam_real_20fps",
        "n_cams":      4,
        "fps":         20,
        "loops":       3,
        "prefer_large": False,
        "desc":        "4카메라 20fps — 스트레스 테스트",
    },
    {
        "label":       "2cam_2obj",
        "n_cams":      2,
        "fps":         15,
        "loops":       3,
        "prefer_large": True,   # 용량 큰 클립 우선 = 다객체 가능성 높음
        "desc":        "2카메라, 가장 큰 클립 선택 (다객체 후보)",
    },
]


# ── 유틸 ─────────────────────────────────────────────────────────────────────
def _pct(data: list[float], p: float) -> float:
    if not data:
        return 0.0
    s   = sorted(data)
    idx = min(int(len(s) * p / 100), len(s) - 1)
    return round(s[idx], 2)


def _lat_stats(lats: list[float]) -> dict:
    return {
        "p50":  _pct(lats, 50),
        "p95":  _pct(lats, 95),
        "p99":  _pct(lats, 99),
        "max":  round(max(lats), 2) if lats else 0.0,
        "mean": round(statistics.mean(lats), 2) if lats else 0.0,
    }


def load_frames(clip_path: Path, target_wh: tuple = (960, 540)) -> list[bytes]:
    """MP4에서 JPEG 프레임을 전부 추출해 메모리에 보관."""
    cap    = cv2.VideoCapture(str(clip_path))
    frames: list[bytes] = []
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if target_wh:
            frame = cv2.resize(frame, target_wh)
        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        frames.append(buf.tobytes())
    cap.release()
    return frames


def get_pipeline_pid() -> int | None:
    pid_file = Path(__file__).parent.parent / "pose_engine.pid"
    if pid_file.exists():
        try:
            return int(pid_file.read_text().strip())
        except Exception:
            pass
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
            if "unified_pipeline" in cmd:
                return proc.pid
        except Exception:
            pass
    return None


def reset_server(wait_s: float = 5.0) -> bool:
    """서버 상태 초기화 후 tracks 빈 배열 확인."""
    try:
        requests.get(f"{SERVER}/reset", timeout=2.0)
    except Exception:
        return False
    t_end = time.time() + wait_s
    while time.time() < t_end:
        try:
            r = requests.get(f"{SERVER}/api/status", timeout=1.0)
            if not r.json().get("tracks"):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return True  # 타임아웃 시에도 계속 진행


def select_clips(scenario: dict, all_clips: list[Path]) -> list[Path]:
    """시나리오에 따라 클립을 카메라 수만큼 할당 (순환)."""
    n_cams  = scenario["n_cams"]
    ordered = sorted(all_clips, key=lambda p: p.stat().st_size,
                     reverse=scenario.get("prefer_large", False))
    return [ordered[i % len(ordered)] for i in range(n_cams)]


# ── 스레드 클래스 ─────────────────────────────────────────────────────────────
class ResourceMonitor(threading.Thread):
    """파이프라인 PID CPU/메모리 샘플링."""

    def __init__(self, pid: int | None):
        super().__init__(name="res-mon", daemon=True)
        self._pid     = pid
        self._samples: list[dict] = []
        self._quit    = threading.Event()

    def stop(self) -> None:
        self._quit.set()
        self.join(timeout=5.0)

    def run(self) -> None:
        proc = psutil.Process(self._pid) if self._pid else None
        while not self._quit.is_set():
            sample: dict = {"ts": time.time(), "sys_cpu": psutil.cpu_percent()}
            if proc:
                try:
                    sample["proc_cpu"]    = proc.cpu_percent()
                    sample["proc_mem_mb"] = proc.memory_info().rss / 1024 / 1024
                except psutil.NoSuchProcess:
                    proc = None
            self._samples.append(sample)
            self._quit.wait(1.0)

    def summary(self) -> dict:
        if not self._samples:
            return {}
        sys_cpus = [s["sys_cpu"] for s in self._samples]
        res: dict = {
            "sys_cpu_mean": round(statistics.mean(sys_cpus), 1),
            "sys_cpu_max":  round(max(sys_cpus), 1),
        }
        proc_s = [s for s in self._samples if "proc_cpu" in s]
        if proc_s:
            cpus = [s["proc_cpu"]    for s in proc_s]
            mems = [s["proc_mem_mb"] for s in proc_s]
            res.update({
                "proc_cpu_mean":    round(statistics.mean(cpus), 1),
                "proc_cpu_max":     round(max(cpus), 1),
                "proc_mem_mb_mean": round(statistics.mean(mems), 1),
                "proc_mem_mb_max":  round(max(mems), 1),
            })
        return res


class CameraStreamer(threading.Thread):
    """단일 카메라 스트림 — 클립 프레임을 loops회 반복 전송."""

    def __init__(self, cam_id: str, frames: list[bytes], fps: float, loops: int):
        super().__init__(name=f"cam-{cam_id}", daemon=True)
        self.cam_id     = cam_id
        self.frames     = frames
        self.fps        = fps
        self.loops      = loops
        self.latencies: list[float] = []
        self.http_drops = 0
        self.sent       = 0
        self.start_t    = 0.0
        self.done_t     = 0.0

    def run(self) -> None:
        interval      = 1.0 / max(self.fps, 0.1)
        total_frames  = len(self.frames) * self.loops
        self.start_t  = time.monotonic()

        for i in range(total_frames):
            t_loop = time.perf_counter()
            jpeg   = self.frames[i % len(self.frames)]
            try:
                t0 = time.perf_counter()
                requests.post(
                    f"{SERVER}/push_frame",
                    data=jpeg,
                    headers={
                        "Content-Type": "image/jpeg",
                        "X-Stream-ID":  self.cam_id,
                    },
                    timeout=REQ_TIMEOUT,
                )
                self.latencies.append((time.perf_counter() - t0) * 1000)
                self.sent += 1
            except Exception:
                self.http_drops += 1

            sleep_t = max(0.0, interval - (time.perf_counter() - t_loop))
            if sleep_t > 0:
                time.sleep(sleep_t)

        self.done_t = time.monotonic()

    @property
    def stats(self) -> dict:
        elapsed = (self.done_t - self.start_t) if self.done_t else 0
        return {
            "cam_id":       self.cam_id,
            "sent":         self.sent,
            "http_drops":   self.http_drops,
            "drop_rate_pct": round(
                self.http_drops / max(1, self.sent + self.http_drops) * 100, 2
            ),
            "elapsed_s":    round(elapsed, 2),
            "actual_fps":   round(self.sent / elapsed, 2) if elapsed > 0 else 0,
            "latency_ms":   _lat_stats(self.latencies),
        }


class FallPoller(threading.Thread):
    """FALL!! 최초 감지 시각 + /api/status 폴링 지연 측정."""

    def __init__(self, stream_start_t: float):
        super().__init__(name="fall-poller", daemon=True)
        self.stream_start_t  = stream_start_t
        self.api_latencies:  list[float] = []
        self.fall_detected_t: float | None = None
        self.fall_latency_ms: float | None = None
        self.max_track_count = 0
        self._quit           = threading.Event()

    def stop(self) -> None:
        self._quit.set()
        self.join(timeout=5.0)

    def run(self) -> None:
        while not self._quit.is_set():
            t0 = time.perf_counter()
            try:
                resp   = requests.get(f"{SERVER}/api/status", timeout=1.0)
                lat    = (time.perf_counter() - t0) * 1000
                self.api_latencies.append(lat)
                tracks = resp.json().get("tracks", [])
                self.max_track_count = max(self.max_track_count, len(tracks))

                if self.fall_detected_t is None:
                    if any(t.get("fall_status") == "FALL!!" for t in tracks):
                        self.fall_detected_t  = time.monotonic()
                        self.fall_latency_ms  = (
                            (self.fall_detected_t - self.stream_start_t) * 1000
                        )
            except Exception:
                pass
            self._quit.wait(POLL_INTERVAL)

    @property
    def api_lat_stats(self) -> dict:
        return _lat_stats(self.api_latencies)


# ── 시나리오 실행 ─────────────────────────────────────────────────────────────
def run_scenario(scenario: dict, all_clips: list[Path], pid: int | None) -> dict:
    label  = scenario["label"]
    n_cams = scenario["n_cams"]
    fps    = scenario["fps"]
    loops  = scenario["loops"]

    print(f"\n{'='*62}")
    print(f"[{label}]  {scenario['desc']}")
    print(f"  카메라 {n_cams}대 · {fps}fps · {loops}루프")

    clip_paths = select_clips(scenario, all_clips)

    # 클립별 프레임 로드 (중복 클립은 한 번만)
    clip_cache: dict[str, list[bytes]] = {}
    for cp in set(clip_paths):
        frames = load_frames(cp)
        clip_cache[str(cp)] = frames
        print(f"  클립: {cp.name}  ({len(frames)}프레임)")

    # 서버 초기화
    print("  /reset 중...", end=" ", flush=True)
    ok = reset_server()
    print("완료" if ok else "타임아웃(계속 진행)")
    time.sleep(2.0)   # YOLO 워커 안정화

    res_mon = ResourceMonitor(pid)
    res_mon.start()

    # 스트리머 준비
    streamers: list[CameraStreamer] = []
    for i, cp in enumerate(clip_paths):
        cam_id   = f"CAM_{i+1:02d}"
        streamer = CameraStreamer(cam_id, clip_cache[str(cp)], fps, loops)
        streamers.append(streamer)

    # stream_start_t → FallPoller 기준 시각
    stream_start_t = time.monotonic()
    fall_poller    = FallPoller(stream_start_t)
    fall_poller.start()

    for s in streamers:
        s.start()

    # 진행 표시 (5초 간격)
    max_elapsed = (len(clip_cache[str(clip_paths[0])]) * loops / fps) + 5
    t_end = time.time() + max_elapsed
    dot_t = time.time() + 5.0
    while any(s.is_alive() for s in streamers):
        now = time.time()
        if now >= dot_t:
            tracks_now = fall_poller.max_track_count
            fall_now   = fall_poller.fall_latency_ms
            print(f"  {now - (stream_start_t + time.time() - time.monotonic()):.0f}s  "
                  f"트랙={tracks_now}  "
                  f"낙상={'감지 ' + str(round(fall_now/1000,1)) + 's' if fall_now else '미감지'}")
            dot_t += 5.0
        time.sleep(0.5)

    print("  전송 완료 — 낙상 감지 대기 중 (최대 90초)...")

    # 전송 후 낙상 추가 대기
    t_extra = time.time() + FALL_TIMEOUT
    while time.time() < t_extra:
        if fall_poller.fall_latency_ms is not None:
            break
        time.sleep(0.5)

    fall_poller.stop()
    res_mon.stop()

    # 결과 집계
    all_lats: list[float] = []
    total_sent  = 0
    total_drops = 0
    for s in streamers:
        all_lats.extend(s.latencies)
        total_sent  += s.sent
        total_drops += s.http_drops

    elapsed_s = max(
        (s.done_t - s.start_t) for s in streamers if s.done_t
    ) if streamers else 0

    return {
        "label":   label,
        "n_cams":  n_cams,
        "fps_target": fps,
        "loops":   loops,
        "elapsed_s": round(elapsed_s, 2),
        "clips":   [cp.name for cp in clip_paths],
        "push_frame": {
            "total_sent":   total_sent,
            "total_drops":  total_drops,
            "drop_rate_pct": round(
                total_drops / max(1, total_sent + total_drops) * 100, 2
            ),
            "actual_fps_per_cam": round(
                total_sent / elapsed_s / n_cams, 2
            ) if elapsed_s > 0 else 0,
            "latency_ms": _lat_stats(all_lats),
        },
        "fall_detection": {
            "detected":       fall_poller.fall_latency_ms is not None,
            "latency_ms":     round(fall_poller.fall_latency_ms, 1)
                              if fall_poller.fall_latency_ms else None,
            "max_track_count": fall_poller.max_track_count,
        },
        "status_api": fall_poller.api_lat_stats,
        "resources":  res_mon.summary(),
        "per_camera": [s.stats for s in streamers],
    }


# ── 결과 출력 ─────────────────────────────────────────────────────────────────
def print_summary(results: list[dict]) -> None:
    hdr = (f"{'시나리오':<18} {'카메라':>4} {'fps':>4} "
           f"{'drop%':>6} {'p50ms':>7} {'p95ms':>7} "
           f"{'낙상감지':>8} {'감지ms':>8} {'트랙':>4} {'CPU%':>6}")
    print(f"\n{'='*len(hdr)}")
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        pf   = r["push_frame"]
        fd   = r["fall_detection"]
        res  = r.get("resources", {})
        lat  = pf["latency_ms"]
        print(
            f"{r['label']:<18} "
            f"{r['n_cams']:>4} "
            f"{r['fps_target']:>4} "
            f"{pf['drop_rate_pct']:>6.1f} "
            f"{lat['p50']:>7.1f} "
            f"{lat['p95']:>7.1f} "
            f"{'O' if fd['detected'] else 'X':>8} "
            f"{str(fd['latency_ms']) if fd['latency_ms'] else '-':>8} "
            f"{fd['max_track_count']:>4} "
            f"{res.get('proc_cpu_mean', res.get('sys_cpu_mean', 0)):>6.1f}"
        )
    print("=" * len(hdr))


# ── 메인 ─────────────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(description="fall_clips 멀티카메라 지연 테스트")
    parser.add_argument("--scenario", help="단일 시나리오 라벨 지정")
    parser.add_argument("--dry-run",  action="store_true",
                        help="클립·시나리오 목록 출력 후 종료")
    parser.add_argument("--list",     action="store_true",
                        help="시나리오 목록 출력")
    parser.add_argument("--clips-dir", default=str(CLIP_DIR),
                        help="fall_clips 디렉토리 경로")
    args = parser.parse_args()

    if args.list:
        for s in SCENARIOS:
            print(f"  {s['label']:20s}  카메라={s['n_cams']}  fps={s['fps']}  "
                  f"루프={s['loops']}  {s['desc']}")
        return

    clip_dir   = Path(args.clips_dir)
    all_clips  = sorted(clip_dir.glob("*.mp4"))
    if not all_clips:
        print(f"오류: {clip_dir} 에서 MP4 클립을 찾지 못했습니다.")
        return

    print(f"[fall_clips 멀티카메라 지연 테스트]")
    print(f"서버: {SERVER}")
    print(f"클립 디렉토리: {clip_dir}")
    print(f"클립 목록:")
    for cp in all_clips:
        print(f"  {cp.name:40s}  {cp.stat().st_size / 1024:.0f} KB")

    if args.dry_run:
        print("\n[dry-run] 시나리오 목록:")
        for s in SCENARIOS:
            clips = select_clips(s, all_clips)
            print(f"  {s['label']:20s}  클립={[c.name for c in clips]}")
        return

    # 서버 접속 확인
    try:
        requests.get(f"{SERVER}/api/status", timeout=3.0)
    except Exception:
        print(f"\n오류: 서버({SERVER})에 접속할 수 없습니다.")
        print("  python unified_pipeline.py 를 먼저 실행하세요.")
        return

    pid = get_pipeline_pid()
    print(f"\n파이프라인 PID: {pid or '(미확인 — 리소스 모니터 제한적)'}")

    # 실행할 시나리오 선택
    scenarios = SCENARIOS
    if args.scenario:
        scenarios = [s for s in SCENARIOS if s["label"] == args.scenario]
        if not scenarios:
            print(f"오류: 시나리오 '{args.scenario}'를 찾지 못했습니다.")
            return

    results: list[dict] = []
    for i, scenario in enumerate(scenarios):
        result = run_scenario(scenario, all_clips, pid)
        results.append(result)

        fd  = result["fall_detection"]
        pf  = result["push_frame"]
        lat = pf["latency_ms"]
        print(f"\n  ── {scenario['label']} 결과 ──")
        print(f"  전송: {pf['total_sent']}프레임  드롭율: {pf['drop_rate_pct']}%")
        print(f"  HTTP 지연: p50={lat['p50']}ms  p95={lat['p95']}ms  max={lat['max']}ms")
        print(f"  낙상 감지: {'O' if fd['detected'] else 'X'}"
              f"  {fd['latency_ms']}ms" if fd["latency_ms"] else "")
        print(f"  최대 추적 트랙: {fd['max_track_count']}개")

        if i < len(scenarios) - 1:
            print(f"\n  [{COOLDOWN_S}초 쿨다운]")
            time.sleep(COOLDOWN_S)

    # 전체 요약 테이블
    print_summary(results)

    # JSON 저장
    ts        = int(time.time())
    out_path  = RESULTS_DIR / f"fall_clips_latency_{ts}.json"
    out_path.write_text(
        json.dumps(
            {"run_ts": ts, "server": SERVER, "scenarios": results},
            ensure_ascii=False, indent=2,
        )
    )
    print(f"\n결과 저장: {out_path}")


if __name__ == "__main__":
    main()
