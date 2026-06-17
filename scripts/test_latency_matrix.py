#!/usr/bin/env python3
"""
멀티 카메라 × 다중 객체 지연 테스트  (캡스톤 발표용)

측정 지표
  · HTTP push_frame 레이턴시  : p50 / p95 / p99 / max  (ms)
  · 실제 달성 처리량           : fps
  · HTTP 드롭률               : % (timeout / connection error)
  · 프레임 스킵 추정           : 전송 fps - 파이프라인 처리 가능 fps
  · 시스템 리소스              : CPU / 메모리 (파이프라인 프로세스)
  · /api/status 응답 지연     : p50 / p95  (ms)

[아키텍처 주의]
  파이프라인(unified_pipeline.py)은 latest_raw[0] 덮어쓰기 방식이므로
  HTTP 오류 없이도 YOLO가 처리하기 전 프레임이 교체될 수 있습니다.
  → HTTP 드롭 = 서버 응답 실패  /  프레임 스킵 = 덮어쓰기로 인한 미처리 (추정)

사용법
  python scripts/test_latency_matrix.py               # 전체 시나리오
  python scripts/test_latency_matrix.py --scenario 4cam_100obj
  python scripts/test_latency_matrix.py --duration 60 # 시나리오당 60초
  python scripts/test_latency_matrix.py --list        # 시나리오 목록
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import psutil
import requests

# ── 설정 ───────────────────────────────────────────────────────────────────
SERVER       = "http://localhost:5001"
RESULTS_DIR  = Path(__file__).parent.parent / "test_results"
RESULTS_DIR.mkdir(exist_ok=True)

STATUS_POLL_INTERVAL = 0.05   # 50 ms
COOLDOWN_S           = 10     # 시나리오 간 쿨다운 (초)
REQ_TIMEOUT          = 2.0    # push_frame 요청 타임아웃 (초)

# ── 시나리오 매트릭스 ──────────────────────────────────────────────────────
# label          : 결과 식별자
# n_cams         : 카메라 수 (시나리오 기술용)
# n_persons      : 동시 송신 스트림 수 (객체 수 시뮬)
# fps            : 스트림당 전송 fps
# duration       : 실행 시간 (초)
SCENARIOS: list[dict] = [
    {"label": "1cam_1obj",   "n_cams": 1, "n_persons": 1,   "fps": 15, "duration": 30},
    {"label": "1cam_10obj",  "n_cams": 1, "n_persons": 10,  "fps": 15, "duration": 30},
    {"label": "2cam_10obj",  "n_cams": 2, "n_persons": 10,  "fps": 15, "duration": 30},
    {"label": "2cam_50obj",  "n_cams": 2, "n_persons": 50,  "fps": 10, "duration": 30},
    {"label": "4cam_10obj",  "n_cams": 4, "n_persons": 10,  "fps": 15, "duration": 30},
    {"label": "4cam_50obj",  "n_cams": 4, "n_persons": 50,  "fps": 10, "duration": 30},
    {"label": "4cam_100obj", "n_cams": 4, "n_persons": 100, "fps": 8,  "duration": 30},
]


# ── 유틸 ───────────────────────────────────────────────────────────────────
def _pct(data: list[float], p: float) -> float:
    if not data:
        return 0.0
    s   = sorted(data)
    idx = min(int(len(s) * p / 100), len(s) - 1)
    return round(s[idx], 2)


def _lat_stats(lats: list[float]) -> dict:
    return {
        "p50": _pct(lats, 50),
        "p95": _pct(lats, 95),
        "p99": _pct(lats, 99),
        "max": round(max(lats), 2) if lats else 0.0,
        "mean": round(statistics.mean(lats), 2) if lats else 0.0,
    }


def make_dummy_frame(width: int = 640, height: int = 480) -> bytes:
    img = np.random.randint(0, 256, (height, width, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes()


# ── 스트림 송신 스레드 ─────────────────────────────────────────────────────
class StreamSender:
    """단일 스트림 (카메라 1대 / 객체 1명 시뮬) 송신 스레드."""

    def __init__(self, stream_id: str, frame: bytes, fps: float):
        self._id       = stream_id
        self._frame    = frame
        self._interval = 1.0 / max(fps, 0.1)
        self.latencies: list[float] = []
        self.http_drops: int = 0   # timeout / connection error
        self.sent: int       = 0
        self._stop = threading.Event()

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, daemon=True,
                                   name=f"stream-{self._id}")
        self._t.start()

    def stop(self) -> None:
        self._stop.set()
        self._t.join(timeout=5.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            t_loop = time.perf_counter()
            try:
                t0 = time.perf_counter()
                requests.post(
                    f"{SERVER}/push_frame",
                    data=self._frame,
                    headers={
                        "Content-Type": "image/jpeg",
                        "X-Stream-ID":  self._id,
                    },
                    timeout=REQ_TIMEOUT,
                )
                self.latencies.append((time.perf_counter() - t0) * 1000)
                self.sent += 1
            except Exception:
                self.http_drops += 1

            sleep_t = max(0.0, self._interval - (time.perf_counter() - t_loop))
            if sleep_t > 0:
                self._stop.wait(sleep_t)

    @property
    def stats(self) -> dict:
        return {
            "stream_id":   self._id,
            "sent":        self.sent,
            "http_drops":  self.http_drops,
            "latency_ms":  _lat_stats(self.latencies),
        }


# ── 리소스 모니터 ──────────────────────────────────────────────────────────
class ResourceMonitor:
    def __init__(self, pid: int | None):
        self._pid     = pid
        self._samples: list[dict] = []
        self._stop    = threading.Event()

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, daemon=True, name="res-mon")
        self._t.start()

    def stop(self) -> None:
        self._stop.set()
        self._t.join(timeout=5.0)

    def _run(self) -> None:
        proc = psutil.Process(self._pid) if self._pid else None
        while not self._stop.is_set():
            sample: dict = {
                "ts":      time.time(),
                "sys_cpu": psutil.cpu_percent(),
            }
            if proc:
                try:
                    sample["proc_cpu"]    = proc.cpu_percent()
                    sample["proc_mem_mb"] = proc.memory_info().rss / 1024 / 1024
                except psutil.NoSuchProcess:
                    proc = None
            self._samples.append(sample)
            self._stop.wait(1.0)

    def summary(self) -> dict:
        if not self._samples:
            return {}
        sys_cpus = [s["sys_cpu"] for s in self._samples]
        res: dict = {
            "sys_cpu_mean": round(statistics.mean(sys_cpus), 1),
            "sys_cpu_max":  round(max(sys_cpus), 1),
        }
        proc_samples = [s for s in self._samples if "proc_cpu" in s]
        if proc_samples:
            cpus = [s["proc_cpu"]    for s in proc_samples]
            mems = [s["proc_mem_mb"] for s in proc_samples]
            res.update({
                "proc_cpu_mean":    round(statistics.mean(cpus), 1),
                "proc_cpu_max":     round(max(cpus), 1),
                "proc_mem_mb_mean": round(statistics.mean(mems), 1),
                "proc_mem_mb_max":  round(max(mems), 1),
            })
        return res


# ── /api/status 폴러 ───────────────────────────────────────────────────────
class StatusPoller:
    """/api/status 응답 지연 측정 + track_count 변화 기록."""

    def __init__(self):
        self.api_latencies: list[float] = []
        self.track_timeline: list[dict] = []   # {ts, track_count}
        self._last_tc = -1
        self._stop    = threading.Event()

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, daemon=True, name="status-poll")
        self._t.start()

    def stop(self) -> None:
        self._stop.set()
        self._t.join(timeout=5.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            t0 = time.perf_counter()
            try:
                resp = requests.get(f"{SERVER}/api/status", timeout=1.0)
                lat  = (time.perf_counter() - t0) * 1000
                self.api_latencies.append(lat)
                tc = len(resp.json().get("tracks", []))
                if tc != self._last_tc:
                    self.track_timeline.append({"ts": round(time.time(), 3), "track_count": tc})
                    self._last_tc = tc
            except Exception:
                pass
            self._stop.wait(STATUS_POLL_INTERVAL)

    @property
    def api_lat_stats(self) -> dict:
        return _lat_stats(self.api_latencies)


# ── 파이프라인 PID 탐색 ────────────────────────────────────────────────────
def get_pipeline_pid() -> int | None:
    pid_file = Path(__file__).parent.parent / "pose_engine.pid"
    if pid_file.exists():
        try:
            return int(pid_file.read_text().strip())
        except Exception:
            pass
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            if "unified_pipeline" in " ".join(proc.info.get("cmdline") or []):
                return proc.pid
        except Exception:
            pass
    return None


# ── 단일 시나리오 실행 ─────────────────────────────────────────────────────
def run_scenario(sc: dict, frame: bytes, pipeline_pid: int | None) -> dict:
    label     = sc["label"]
    n_cams    = sc["n_cams"]
    n_persons = sc["n_persons"]
    fps       = sc["fps"]
    duration  = sc["duration"]

    total_fps_target = n_persons * fps

    print(f"\n{'─'*60}")
    print(f"[시나리오] {label}")
    print(f"  카메라 {n_cams}개 | 동시 스트림 {n_persons:3d}개 | {fps}fps × {n_persons} = {total_fps_target} fps | {duration}초")

    # 서버 연결 확인
    try:
        requests.get(f"{SERVER}/api/status", timeout=3.0)
    except Exception:
        print(f"  [ERROR] 서버({SERVER}) 응답 없음 — 시나리오 건너뜀")
        return {"label": label, "error": "server_unreachable",
                "n_cams": n_cams, "n_persons": n_persons}

    senders  = [StreamSender(f"S{i+1:03d}", frame, fps) for i in range(n_persons)]
    res_mon  = ResourceMonitor(pipeline_pid)
    st_poll  = StatusPoller()

    # 시작
    t0 = time.time()
    res_mon.start()
    st_poll.start()
    for s in senders:
        s.start()

    # 진행 출력 (5초 단위)
    for _tick in range(duration // 5):
        time.sleep(5.0)
        elapsed = time.time() - t0
        sent_now  = sum(s.sent        for s in senders)
        drops_now = sum(s.http_drops  for s in senders)
        tput = sent_now / elapsed if elapsed > 0 else 0
        print(f"  {elapsed:4.0f}s | 전송 {sent_now:6d} | HTTP드롭 {drops_now:4d} | {tput:6.1f} fps")

    # 정지
    for s in senders:
        s.stop()
    st_poll.stop()
    res_mon.stop()
    elapsed = time.time() - t0

    # 집계
    all_lats    = [lat for s in senders for lat in s.latencies]
    total_sent  = sum(s.sent       for s in senders)
    total_drops = sum(s.http_drops for s in senders)
    total_req   = total_sent + total_drops
    drop_rate   = total_drops / total_req * 100 if total_req > 0 else 0.0
    throughput  = total_sent / elapsed

    # 프레임 스킵 추정 (전송 fps - 이론 처리 fps)
    # 파이프라인은 단일 스레드 YOLO, 실제 처리 fps는 외부 측정 불가 (더미 프레임이므로 YOLO 부하 낮음)
    skip_est_fps = max(0.0, round(total_fps_target - throughput, 1))

    result: dict = {
        "label":             label,
        "n_cams":            n_cams,
        "n_persons":         n_persons,
        "fps_target":        fps,
        "total_fps_target":  total_fps_target,
        "duration_s":        round(elapsed, 2),
        "total_sent":        total_sent,
        "total_http_drops":  total_drops,
        "http_drop_rate_pct": round(drop_rate, 2),
        "throughput_fps":    round(throughput, 1),
        "frame_skip_est_fps": skip_est_fps,
        "push_frame_latency_ms": _lat_stats(all_lats),
        "status_api_latency_ms": st_poll.api_lat_stats,
        "resource":          res_mon.summary(),
        "track_timeline":    st_poll.track_timeline,
        "per_stream_stats":  [s.stats for s in senders],
    }

    lms = result["push_frame_latency_ms"]
    sms = result["status_api_latency_ms"]
    res = result["resource"]
    print(f"\n  ▶ 처리량:    {throughput:.1f} fps  (목표 {total_fps_target} fps)")
    print(f"  ▶ HTTP 드롭: {drop_rate:.2f}%  ({total_drops}/{total_req})")
    print(f"  ▶ 레이턴시:  p50={lms['p50']}  p95={lms['p95']}  p99={lms['p99']}  max={lms['max']} ms")
    print(f"  ▶ status API: p50={sms['p50']}  p95={sms['p95']} ms")
    if res:
        cpu = res.get("proc_cpu_mean", res.get("sys_cpu_mean", "N/A"))
        mem = res.get("proc_mem_mb_mean", "N/A")
        print(f"  ▶ 리소스:    CPU={cpu}%  MEM={mem}MB")

    return result


# ── 결과 저장 (JSON + CSV) ─────────────────────────────────────────────────
def save_results(results: list[dict], ts: int) -> tuple[Path, Path]:
    json_path = RESULTS_DIR / f"latency_matrix_{ts}.json"
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=2))

    csv_path = RESULTS_DIR / f"latency_summary_{ts}.csv"
    fieldnames = [
        "시나리오", "카메라수", "동시스트림(객체수)", "스트림당fps", "총목표fps",
        "실제처리량(fps)", "HTTP드롭률(%)",
        "레이턴시_p50(ms)", "레이턴시_p95(ms)", "레이턴시_p99(ms)", "레이턴시_max(ms)", "레이턴시_mean(ms)",
        "statusAPI_p50(ms)", "statusAPI_p95(ms)",
        "프로세스CPU평균(%)", "프로세스CPU최대(%)", "시스템CPU평균(%)",
        "메모리평균(MB)", "메모리최대(MB)",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in results:
            if "error" in r:
                w.writerow({"시나리오": r["label"], "카메라수": r.get("n_cams", ""),
                             "동시스트림(객체수)": r.get("n_persons", ""),
                             **{k: "ERROR" for k in fieldnames
                                if k not in ("시나리오", "카메라수", "동시스트림(객체수)")}})
                continue
            lms = r.get("push_frame_latency_ms", {})
            sms = r.get("status_api_latency_ms", {})
            res = r.get("resource", {})
            w.writerow({
                "시나리오":             r["label"],
                "카메라수":             r["n_cams"],
                "동시스트림(객체수)":   r["n_persons"],
                "스트림당fps":          r["fps_target"],
                "총목표fps":            r["total_fps_target"],
                "실제처리량(fps)":      r["throughput_fps"],
                "HTTP드롭률(%)":        r["http_drop_rate_pct"],
                "레이턴시_p50(ms)":     lms.get("p50", ""),
                "레이턴시_p95(ms)":     lms.get("p95", ""),
                "레이턴시_p99(ms)":     lms.get("p99", ""),
                "레이턴시_max(ms)":     lms.get("max", ""),
                "레이턴시_mean(ms)":    lms.get("mean", ""),
                "statusAPI_p50(ms)":    sms.get("p50", ""),
                "statusAPI_p95(ms)":    sms.get("p95", ""),
                "프로세스CPU평균(%)":   res.get("proc_cpu_mean", ""),
                "프로세스CPU최대(%)":   res.get("proc_cpu_max", ""),
                "시스템CPU평균(%)":     res.get("sys_cpu_mean", ""),
                "메모리평균(MB)":       res.get("proc_mem_mb_mean", ""),
                "메모리최대(MB)":       res.get("proc_mem_mb_max", ""),
            })

    return json_path, csv_path


# ── 콘솔 요약 출력 ─────────────────────────────────────────────────────────
def print_summary(results: list[dict]) -> None:
    ok = [r for r in results if "error" not in r]
    if not ok:
        print("\n[WARN] 성공한 시나리오가 없습니다.")
        return

    W = 100
    print(f"\n{'='*W}")
    print(" 지연 테스트 최종 요약 — 캡스톤 발표용")
    print(f"{'='*W}")
    hdr = (f"{'시나리오':<18} {'카메라':>5} {'스트림':>6} {'목표fps':>8} {'처리량':>8} "
           f"{'드롭%':>6} {'p50':>7} {'p95':>7} {'p99':>7} {'CPU%':>6} {'MEM MB':>7}")
    print(hdr)
    print("─" * W)
    for r in ok:
        lms = r.get("push_frame_latency_ms", {})
        res = r.get("resource", {})
        cpu = res.get("proc_cpu_mean", res.get("sys_cpu_mean", "-"))
        mem = res.get("proc_mem_mb_mean", "-")
        print(
            f"{r['label']:<18} {r['n_cams']:>5} {r['n_persons']:>6} "
            f"{r['total_fps_target']:>8} {r['throughput_fps']:>8.1f} "
            f"{r['http_drop_rate_pct']:>5.1f}% "
            f"{lms.get('p50',''):>7} {lms.get('p95',''):>7} {lms.get('p99',''):>7} "
            f"{str(cpu):>6} {str(mem):>7}"
        )
    print("─" * W)
    print("  * 레이턴시 단위: ms  /  처리량: fps  /  드롭: HTTP timeout/error 기준")
    print("  * 더미 프레임 사용 — 실제 낙상·얼굴 처리 부하 미포함")


# ── 메인 ──────────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(
        description="멀티 카메라 × 다중 객체 지연 테스트 (캡스톤)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--scenario", help="특정 시나리오 label (미지정 시 전체 실행)")
    parser.add_argument("--duration", type=int, default=None,
                        help="시나리오당 실행 시간(초) 오버라이드")
    parser.add_argument("--cooldown", type=int, default=COOLDOWN_S,
                        help=f"시나리오 간 쿨다운(초, 기본={COOLDOWN_S})")
    parser.add_argument("--server",  default=SERVER,
                        help=f"파이프라인 서버 주소 (기본={SERVER})")
    parser.add_argument("--list", action="store_true", help="시나리오 목록 출력 후 종료")
    args = parser.parse_args()

    if args.list:
        print(f"{'label':<18} {'n_cams':>7} {'n_persons':>10} {'fps':>5} {'duration':>9}")
        for s in SCENARIOS:
            print(f"{s['label']:<18} {s['n_cams']:>7} {s['n_persons']:>10} "
                  f"{s['fps']:>5} {s['duration']:>8}s")
        return

    if args.server != SERVER:
        globals()["SERVER"] = args.server

    # 파이프라인 PID 탐색
    pid = get_pipeline_pid()
    if pid:
        print(f"[INFO] 파이프라인 PID: {pid} — 리소스 모니터링 활성")
    else:
        print("[WARN] 파이프라인 프로세스를 찾지 못했습니다. 리소스 모니터링 비활성.")

    # 더미 프레임 생성 (전 시나리오 공유)
    print("[INFO] 더미 프레임 생성 중 (640×480 JPEG)...")
    frame = make_dummy_frame()
    print(f"       {len(frame):,} bytes/frame")

    # 시나리오 선택
    targets = SCENARIOS
    if args.scenario:
        targets = [s for s in SCENARIOS if s["label"] == args.scenario]
        if not targets:
            valid = [s["label"] for s in SCENARIOS]
            print(f"[ERROR] '{args.scenario}' 없음. 사용 가능: {valid}")
            return
    if args.duration is not None:
        targets = [{**s, "duration": args.duration} for s in targets]

    ts = int(time.time())
    print(f"\n[INFO] 시나리오 {len(targets)}개 실행 시작 — 결과: {RESULTS_DIR}")
    print(f"[INFO] 시나리오당 {targets[0]['duration']}초 + 쿨다운 {args.cooldown}초")
    total_min = (targets[0]["duration"] + args.cooldown) * len(targets) / 60
    print(f"[INFO] 예상 총 소요 시간: 약 {total_min:.0f}분\n")

    results: list[dict] = []
    for i, sc in enumerate(targets, 1):
        r = run_scenario(sc, frame, pid)
        results.append(r)
        if i < len(targets):
            print(f"\n  [{i}/{len(targets)}] 완료 — {args.cooldown}초 쿨다운 중...")
            time.sleep(args.cooldown)

    print_summary(results)

    json_path, csv_path = save_results(results, ts)
    print(f"\n[결과 저장]")
    print(f"  JSON : {json_path}")
    print(f"  CSV  : {csv_path}  ← 스프레드시트에 바로 붙여넣기 가능")


if __name__ == "__main__":
    main()
