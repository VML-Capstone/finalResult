#!/usr/bin/env python3
"""
실제 처리 부하 테스트 — YOLO / 낙상 / 얼굴 포함  (캡스톤 발표용)

[테스트 항목]
  A. YOLO 처리 fps          : status 변화 감지로 실제 추론 속도 측정
  B. 초기 감지 지연          : 첫 프레임 전송 → /api/status track 등장 (ms)
  C. 낙상 감지 지연          : 낙상 영상 시작 → FALL!! 등장 (초)
  D. 입력 fps 변화 영향      : 전송 속도 단계별(5~30fps) YOLO 처리량 변화

[아키텍처 특성 — 결과 해석 기준]
  · latest_raw[0] 덮어쓰기 모델: 전송 fps > YOLO fps 이면 프레임 스킵 발생
  · HTTP 드롭률은 항상 0%에 가깝지만 실제 처리된 프레임은 적을 수 있음
  · YOLO fps 한계가 시스템 처리 용량의 실질적 상한

사용법
  python scripts/test_real_processing.py                    # 자동 영상 선택
  python scripts/test_real_processing.py --video clip.mp4   # 영상 지정
  python scripts/test_real_processing.py --skip-fall        # 낙상 테스트 건너뜀
"""
from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import requests

SERVER      = "http://localhost:5001"
RESULTS_DIR = Path(__file__).parent.parent / "test_results"
RESULTS_DIR.mkdir(exist_ok=True)
FALL_CLIPS  = Path(__file__).parent.parent / "fall_clips"

POLL_MS  = 100    # status 폴링 간격 (ms) — YOLO fps 측정 정밀도
BBOX_EPS = 3      # bbox 좌표 변화 최소 임계 (px) — 노이즈 제거


# ── 영상 프레임 로드 ───────────────────────────────────────────────────────
def load_video_frames(path: Path, max_frames: int = 600, target_wh: tuple = (960, 540)) -> list[bytes]:
    """영상에서 JPEG 프레임 추출. target_wh로 리사이즈하여 전송 크기 조절."""
    cap    = cv2.VideoCapture(str(path))
    fps    = cap.get(cv2.CAP_PROP_FPS) or 10.0
    frames = []
    while len(frames) < max_frames:
        ret, frame = cap.read()
        if not ret:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ret, frame = cap.read()
            if not ret:
                break
        if target_wh:
            frame = cv2.resize(frame, target_wh)
        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        frames.append(buf.tobytes())
    cap.release()
    return frames, fps


def select_fall_video() -> Path | None:
    """fall_clips/ 에서 가장 긴 영상 선택."""
    mp4s = sorted(FALL_CLIPS.glob("*.mp4"), key=lambda p: p.stat().st_size, reverse=True)
    return mp4s[0] if mp4s else None


# ── /api/status 상태 비교 ──────────────────────────────────────────────────
def _tracks_key(tracks: list[dict]) -> str:
    """tracks 목록을 비교 가능한 문자열 키로 변환."""
    rows = []
    for t in sorted(tracks, key=lambda x: x.get("track_id", 0)):
        b = t.get("bbox", [])
        rows.append(
            f"{t.get('track_id')}|"
            f"{round(t.get('fall_score', 0), 2)}|"
            f"{[round(v / BBOX_EPS) * BBOX_EPS for v in b]}"
        )
    return ";".join(rows)


def _has_fall(tracks: list[dict]) -> bool:
    return any(t.get("fall_status") == "FALL!!" for t in tracks)


def _has_face(tracks: list[dict]) -> bool:
    return any(
        t.get("person_id") and t["person_id"].lower() not in ("", "unknown")
        for t in tracks
    )


# ── 단일 프레임 전송 ───────────────────────────────────────────────────────
def push_frame(jpeg: bytes) -> float:
    """단일 프레임 전송, HTTP 레이턴시(ms) 반환. 실패 시 -1."""
    try:
        t0 = time.perf_counter()
        requests.post(f"{SERVER}/push_frame", data=jpeg,
                      headers={"Content-Type": "image/jpeg"}, timeout=2.0)
        return (time.perf_counter() - t0) * 1000
    except Exception:
        return -1.0


# ══════════════════════════════════════════════════════════════════════════════
# 테스트 A — YOLO 처리 fps 측정
# ══════════════════════════════════════════════════════════════════════════════
def test_yolo_throughput(frames: list[bytes], send_fps: float = 30.0,
                         duration: int = 20) -> dict:
    """
    실제 영상을 send_fps로 전송하면서 /api/status 변화를 카운팅,
    YOLO 실제 추론 처리 속도를 추정한다.
    """
    print(f"\n{'─'*60}")
    print(f"[테스트 A] YOLO 처리 fps 측정")
    print(f"  전송 {send_fps}fps × {duration}초 | status 폴링 {POLL_MS}ms")

    interval = 1.0 / send_fps
    yolo_events  = 0      # status 변화 횟수 = YOLO 처리 이벤트 추정
    http_lats: list[float] = []
    stop_send = threading.Event()
    stop_poll = threading.Event()
    prev_key  = ""

    def _sender():
        i = 0
        while not stop_send.is_set():
            t0  = time.perf_counter()
            lat = push_frame(frames[i % len(frames)])
            if lat >= 0:
                http_lats.append(lat)
            i += 1
            sleep_t = max(0.0, interval - (time.perf_counter() - t0))
            if sleep_t > 0:
                stop_send.wait(sleep_t)

    def _poller():
        nonlocal yolo_events, prev_key
        while not stop_poll.is_set():
            try:
                resp  = requests.get(f"{SERVER}/api/status", timeout=1.0)
                tracks = resp.json().get("tracks", [])
                key   = _tracks_key(tracks)
                if key and key != prev_key:
                    yolo_events += 1
                    prev_key = key
            except Exception:
                pass
            stop_poll.wait(POLL_MS / 1000)

    sender_t = threading.Thread(target=_sender, daemon=True)
    poller_t = threading.Thread(target=_poller, daemon=True)

    t0 = time.time()
    sender_t.start()
    poller_t.start()
    time.sleep(duration)
    stop_send.set()
    stop_poll.set()
    sender_t.join(timeout=5)
    poller_t.join(timeout=5)
    elapsed = time.time() - t0

    yolo_fps  = round(yolo_events / elapsed, 2)
    http_sent = len(http_lats)
    skip_pct  = max(0.0, round((1 - yolo_fps / send_fps) * 100, 1)) if send_fps > 0 else 0

    result = {
        "test":         "A_yolo_throughput",
        "send_fps":     send_fps,
        "duration_s":   round(elapsed, 1),
        "http_sent":    http_sent,
        "yolo_fps_est": yolo_fps,
        "frame_skip_pct": skip_pct,
        "http_latency_ms": {
            "mean": round(statistics.mean(http_lats), 2) if http_lats else 0,
            "p95":  round(sorted(http_lats)[int(len(http_lats) * 0.95)], 2) if len(http_lats) > 5 else 0,
        },
    }
    print(f"  ▶ HTTP 전송: {http_sent}프레임 ({http_sent/elapsed:.1f}fps)")
    print(f"  ▶ YOLO 처리: 약 {yolo_fps}fps  (프레임 스킵 추정 {skip_pct}%)")
    return result


# ══════════════════════════════════════════════════════════════════════════════
# 테스트 B — 초기 감지 지연
# ══════════════════════════════════════════════════════════════════════════════
def test_detection_latency(frames: list[bytes], send_fps: float = 15.0,
                           timeout_s: float = 10.0, n_trials: int = 3) -> dict:
    """
    상태 리셋 후 첫 프레임 전송 → /api/status에 track 등장까지의 지연 측정.
    n_trials 반복 후 평균 산출.
    """
    print(f"\n{'─'*60}")
    print(f"[테스트 B] 초기 감지 지연  ({n_trials}회 반복)")

    interval  = 1.0 / send_fps
    latencies = []

    for trial in range(1, n_trials + 1):
        # 상태 리셋
        try:
            requests.get(f"{SERVER}/reset", timeout=2.0)
        except Exception:
            pass
        time.sleep(1.5)   # YOLO 내부 상태 정리 대기

        stop_ev   = threading.Event()
        detected  = threading.Event()
        t_detect  = [0.0]

        def _poll_detect():
            while not stop_ev.is_set():
                try:
                    resp   = requests.get(f"{SERVER}/api/status", timeout=1.0)
                    tracks = resp.json().get("tracks", [])
                    if len(tracks) > 0 and not detected.is_set():
                        t_detect[0] = time.perf_counter()
                        detected.set()
                except Exception:
                    pass
                stop_ev.wait(0.05)

        poll_t = threading.Thread(target=_poll_detect, daemon=True)
        poll_t.start()

        # 첫 프레임 전송
        t_send = time.perf_counter()
        i = 0
        while not detected.is_set() and (time.perf_counter() - t_send) < timeout_s:
            t0  = time.perf_counter()
            push_frame(frames[i % len(frames)])
            i  += 1
            sleep_t = max(0.0, interval - (time.perf_counter() - t0))
            if sleep_t > 0:
                time.sleep(sleep_t)

        stop_ev.set()
        poll_t.join(timeout=3)

        if detected.is_set():
            lat_ms = (t_detect[0] - t_send) * 1000
            latencies.append(lat_ms)
            print(f"  시도 {trial}: {lat_ms:.0f} ms")
        else:
            print(f"  시도 {trial}: TIMEOUT ({timeout_s}s 내 미감지)")

        time.sleep(2.0)  # 시도 간 간격

    result: dict = {"test": "B_detection_latency", "send_fps": send_fps,
                    "n_trials": n_trials, "latencies_ms": [round(l, 1) for l in latencies]}
    if latencies:
        result.update({
            "mean_ms": round(statistics.mean(latencies), 1),
            "min_ms":  round(min(latencies), 1),
            "max_ms":  round(max(latencies), 1),
        })
        print(f"  ▶ 평균 {result['mean_ms']}ms  최소 {result['min_ms']}ms  최대 {result['max_ms']}ms")
    else:
        print("  ▶ 감지 실패 — 영상에 사람이 없거나 파이프라인 문제")

    return result


# ══════════════════════════════════════════════════════════════════════════════
# 테스트 C — 낙상 감지 지연
# ══════════════════════════════════════════════════════════════════════════════
def test_fall_latency(frames: list[bytes], send_fps: float = 12.0,
                      timeout_s: float = 60.0) -> dict:
    """
    낙상 영상 프레임을 반복 전송하고 FALL!! 상태 등장까지의 시간을 측정.
    WINDOW_SIZE=60 → 최소 60프레임 축적 필요, send_fps=12 기준 ~5초 기대.
    """
    print(f"\n{'─'*60}")
    print(f"[테스트 C] 낙상 감지 지연")
    print(f"  전송 {send_fps}fps | 타임아웃 {timeout_s}s")
    print(f"  (낙상 판정 조건: WINDOW_SIZE=60프레임 축적 + MIN_FALL_FRAMES=10 연속)")

    # 리셋
    try:
        requests.get(f"{SERVER}/reset", timeout=2.0)
    except Exception:
        pass
    time.sleep(2.0)

    interval  = 1.0 / send_fps
    stop_ev   = threading.Event()
    fall_ev   = threading.Event()
    face_ev   = threading.Event()
    t_fall    = [0.0]
    t_face    = [0.0]
    yolo_evts = [0]
    prev_key  = [""]
    timeline: list[dict] = []

    def _poller():
        while not stop_ev.is_set():
            try:
                resp   = requests.get(f"{SERVER}/api/status", timeout=1.0)
                data   = resp.json()
                tracks = data.get("tracks", [])
                now    = time.perf_counter()
                key    = _tracks_key(tracks)

                if key != prev_key[0]:
                    yolo_evts[0] += 1
                    prev_key[0]  = key

                tc = len(tracks)
                timeline.append({
                    "t": round(time.perf_counter(), 3),
                    "tracks": tc,
                    "fall":   _has_fall(tracks),
                    "face":   _has_face(tracks),
                    "scores": [round(t.get("fall_score", 0), 3) for t in tracks],
                })

                if _has_fall(tracks) and not fall_ev.is_set():
                    t_fall[0] = now
                    fall_ev.set()

                if _has_face(tracks) and not face_ev.is_set():
                    t_face[0] = now
                    face_ev.set()

            except Exception:
                pass
            stop_ev.wait(POLL_MS / 1000)

    poll_t = threading.Thread(target=_poller, daemon=True)
    poll_t.start()

    t_start = time.perf_counter()
    i = 0
    frames_sent = 0
    print("  전송 중...", end="", flush=True)

    while (time.perf_counter() - t_start) < timeout_s:
        t0 = time.perf_counter()
        push_frame(frames[i % len(frames)])
        frames_sent += 1
        i += 1
        elapsed = time.perf_counter() - t_start

        if int(elapsed) % 5 == 0 and int(elapsed) > 0:
            # 5초 단위 진행 출력
            pass

        if fall_ev.is_set() and face_ev.is_set():
            break

        sleep_t = max(0.0, interval - (time.perf_counter() - t0))
        if sleep_t > 0:
            time.sleep(sleep_t)

    # 마저 기다리기 (fall은 됐지만 face 안 된 경우 최대 10초 추가)
    if fall_ev.is_set() and not face_ev.is_set():
        extra_deadline = time.perf_counter() + 10.0
        while time.perf_counter() < extra_deadline and not face_ev.is_set():
            push_frame(frames[i % len(frames)])
            i += 1
            frames_sent += 1
            time.sleep(1.0 / send_fps)

    stop_ev.set()
    poll_t.join(timeout=3)
    elapsed = time.perf_counter() - t_start
    print()

    fall_lat  = round((t_fall[0] - t_start), 2) if fall_ev.is_set() else None
    face_lat  = round((t_face[0] - t_start), 2) if face_ev.is_set() else None
    yolo_fps  = round(yolo_evts[0] / elapsed, 2)

    result: dict = {
        "test":           "C_fall_latency",
        "send_fps":       send_fps,
        "frames_sent":    frames_sent,
        "elapsed_s":      round(elapsed, 2),
        "yolo_fps_est":   yolo_fps,
        "fall_detected":  fall_ev.is_set(),
        "fall_latency_s": fall_lat,
        "face_detected":  face_ev.is_set(),
        "face_latency_s": face_lat,
        "timeline":       timeline,
    }

    if fall_ev.is_set():
        print(f"  ▶ 낙상 감지:    {fall_lat:.1f}초  ({int(fall_lat * send_fps)}프레임 전송 시점)")
    else:
        print(f"  ▶ 낙상 감지:    TIMEOUT ({timeout_s}s 내 미감지)")

    if face_ev.is_set():
        print(f"  ▶ 얼굴 인식:    {face_lat:.1f}초")
    else:
        print(f"  ▶ 얼굴 인식:    미식별 (등록 안된 얼굴이거나 영상 품질 문제)")

    print(f"  ▶ YOLO 처리:    ~{yolo_fps}fps  (전체 {frames_sent}프레임 전송)")
    return result


# ══════════════════════════════════════════════════════════════════════════════
# 테스트 D — 입력 fps 변화에 따른 YOLO 처리량 분석
# ══════════════════════════════════════════════════════════════════════════════
def test_fps_impact(frames: list[bytes], fps_steps: list[float] | None = None,
                    duration: int = 15) -> dict:
    """
    전송 fps를 단계별로 올려가며 YOLO 처리량이 어떻게 변하는지 측정.
    latest_raw[0] 덮어쓰기 구조이므로, 입력 fps와 무관하게 YOLO 처리량이
    일정해야 한다는 가설 검증.
    """
    if fps_steps is None:
        fps_steps = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]

    print(f"\n{'─'*60}")
    print(f"[테스트 D] 입력 fps 변화 → YOLO 처리량 영향 분석")
    print(f"  fps 단계: {fps_steps}  |  단계당 {duration}초")

    step_results = []

    for send_fps in fps_steps:
        interval    = 1.0 / send_fps
        yolo_evts   = 0
        http_sent   = 0
        prev_key    = ""
        stop_ev     = threading.Event()

        def _sender_d():
            nonlocal http_sent
            i = 0
            while not stop_ev.is_set():
                t0 = time.perf_counter()
                if push_frame(frames[i % len(frames)]) >= 0:
                    http_sent += 1
                i += 1
                sleep_t = max(0.0, interval - (time.perf_counter() - t0))
                if sleep_t > 0:
                    stop_ev.wait(sleep_t)

        def _poller_d():
            nonlocal yolo_evts, prev_key
            while not stop_ev.is_set():
                try:
                    resp  = requests.get(f"{SERVER}/api/status", timeout=1.0)
                    key   = _tracks_key(resp.json().get("tracks", []))
                    if key and key != prev_key:
                        yolo_evts += 1
                        prev_key  = key
                except Exception:
                    pass
                stop_ev.wait(POLL_MS / 1000)

        sender_t = threading.Thread(target=_sender_d, daemon=True)
        poller_t = threading.Thread(target=_poller_d, daemon=True)

        t0 = time.time()
        sender_t.start()
        poller_t.start()
        time.sleep(duration)
        stop_ev.set()
        sender_t.join(timeout=5)
        poller_t.join(timeout=5)
        elapsed = time.time() - t0

        y_fps  = round(yolo_evts / elapsed, 2)
        skip   = max(0.0, round((1 - y_fps / send_fps) * 100, 1))
        step_results.append({
            "send_fps":       send_fps,
            "http_sent":      http_sent,
            "yolo_fps_est":   y_fps,
            "frame_skip_pct": skip,
        })
        print(f"  전송 {send_fps:4.0f}fps → YOLO ~{y_fps:5.2f}fps  (스킵 {skip:5.1f}%)")
        time.sleep(2.0)

    return {"test": "D_fps_impact", "duration_per_step": duration, "steps": step_results}


# ══════════════════════════════════════════════════════════════════════════════
# 결과 저장 + 요약 출력
# ══════════════════════════════════════════════════════════════════════════════
def save_and_print(results: list[dict], video_name: str, ts: int) -> Path:
    payload = {"video": video_name, "timestamp": ts, "results": results}
    out     = RESULTS_DIR / f"real_processing_{ts}.json"
    out.write_text(__import__("json").dumps(payload, ensure_ascii=False, indent=2))

    print(f"\n{'='*70}")
    print(" 실제 처리 부하 테스트 — 최종 요약")
    print(f"{'='*70}")
    for r in results:
        t = r.get("test", "")
        if t == "A_yolo_throughput":
            print(f"  [A] YOLO 처리 fps: ~{r['yolo_fps_est']} fps  (전송 {r['send_fps']}fps, 스킵 {r['frame_skip_pct']}%)")
        elif t == "B_detection_latency":
            if r.get("mean_ms"):
                print(f"  [B] 초기 감지 지연: 평균 {r['mean_ms']}ms  (min {r['min_ms']}ms / max {r['max_ms']}ms)")
            else:
                print(f"  [B] 초기 감지 지연: 측정 실패")
        elif t == "C_fall_latency":
            fl = f"{r['fall_latency_s']:.1f}s" if r.get("fall_latency_s") else "미감지"
            fc = f"{r['face_latency_s']:.1f}s" if r.get("face_latency_s") else "미식별"
            print(f"  [C] 낙상 감지 지연: {fl}  |  얼굴 인식 지연: {fc}  (YOLO ~{r['yolo_fps_est']}fps)")
        elif t == "D_fps_impact":
            print(f"  [D] 입력 fps 변화 영향:")
            for s in r["steps"]:
                bar = "■" * int(s["yolo_fps_est"])
                print(f"       {s['send_fps']:4.0f}fps 전송 → YOLO {s['yolo_fps_est']:5.2f}fps  {bar}")
    print(f"\n  결과: {out}")
    return out


# ══════════════════════════════════════════════════════════════════════════════
# 메인
# ══════════════════════════════════════════════════════════════════════════════
def main():
    parser = argparse.ArgumentParser(description="실제 처리 부하 테스트 (캡스톤)")
    parser.add_argument("--video",      help="테스트 영상 경로 (미지정 시 fall_clips 자동 선택)")
    parser.add_argument("--skip-fall",  action="store_true", help="낙상 감지 지연 테스트 건너뜀")
    parser.add_argument("--skip-fps",   action="store_true", help="fps 영향 분석 테스트 건너뜀")
    parser.add_argument("--resize",     type=str, default="960x540",
                        help="전송 해상도 (기본 960x540, '원본'으로 리사이즈 없음)")
    args = parser.parse_args()

    # 서버 확인
    try:
        requests.get(f"{SERVER}/api/status", timeout=3.0)
    except Exception:
        print(f"[ERROR] 서버({SERVER}) 응답 없음 — unified_pipeline.py가 실행 중인지 확인")
        return

    # 영상 선택
    if args.video:
        video_path = Path(args.video)
    else:
        video_path = select_fall_video()
        if not video_path:
            print("[ERROR] fall_clips/ 에 영상 없음. --video로 경로 지정하세요.")
            return

    print(f"[INFO] 테스트 영상: {video_path.name}")

    # 리사이즈 설정
    target_wh = None
    if args.resize and args.resize != "원본":
        try:
            w, h = map(int, args.resize.lower().split("x"))
            target_wh = (w, h)
        except Exception:
            pass

    print(f"[INFO] 전송 해상도: {target_wh or '원본'}")
    print("[INFO] 프레임 로드 중...")
    frames, orig_fps = load_video_frames(video_path, max_frames=600, target_wh=target_wh)
    if not frames:
        print("[ERROR] 프레임 로드 실패")
        return

    print(f"       {len(frames)}프레임 로드 완료 (원본 {orig_fps}fps, {len(frames[0]):,} bytes/frame)")

    ts      = int(time.time())
    results = []

    # ── 테스트 A: YOLO throughput ─────────────────────────────────────────
    results.append(test_yolo_throughput(frames, send_fps=30.0, duration=20))
    time.sleep(3)

    # ── 테스트 B: 초기 감지 지연 ──────────────────────────────────────────
    results.append(test_detection_latency(frames, send_fps=15.0, timeout_s=10.0, n_trials=3))
    time.sleep(3)

    # ── 테스트 C: 낙상 감지 지연 ─────────────────────────────────────────
    if not args.skip_fall:
        results.append(test_fall_latency(frames, send_fps=12.0, timeout_s=60.0))
        time.sleep(5)
    else:
        print("\n[SKIP] 낙상 감지 지연 테스트 건너뜀")

    # ── 테스트 D: fps 영향 분석 ───────────────────────────────────────────
    if not args.skip_fps:
        results.append(test_fps_impact(frames, fps_steps=[5, 10, 15, 20, 25, 30], duration=15))
    else:
        print("\n[SKIP] fps 영향 분석 테스트 건너뜀")

    save_and_print(results, video_path.name, ts)


if __name__ == "__main__":
    main()
