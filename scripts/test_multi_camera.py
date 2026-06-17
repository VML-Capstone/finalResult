"""
멀티 카메라 시뮬레이션 테스트
여러 영상을 동시에 단일 파이프라인 서버에 전송해 다중 스트림 처리 검증

사용법:
  python scripts/test_multi_camera.py                          # 2개 더미 스트림
  python scripts/test_multi_camera.py --videos vid1.mp4 vid2.mp4
  python scripts/test_multi_camera.py --cams 4                 # N개 더미 카메라 동시
"""
import argparse
import json
import statistics
import threading
import time
from pathlib import Path

import cv2
import requests
import psutil

SERVER = "http://localhost:5001"
RESULTS_DIR = Path(__file__).parent.parent / "test_results"
RESULTS_DIR.mkdir(exist_ok=True)


def make_dummy_frame(width=640, height=480) -> bytes:
    import numpy as np
    img = np.random.randint(0, 256, (height, width, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes()


def load_frames(video_path: Path, max_frames: int = 200) -> list[bytes]:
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


class CameraSimulator:
    """단일 카메라 스트림 시뮬레이터"""

    def __init__(self, cam_id: str, frames: list[bytes], fps: float = 15.0):
        self.cam_id   = cam_id
        self.frames   = frames
        self.fps      = fps
        self.latencies: list[float] = []
        self.errors   = 0
        self.sent     = 0
        self._stop    = threading.Event()

    def start(self):
        self._thread = threading.Thread(target=self._run, name=f"cam-{self.cam_id}", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5.0)

    def _run(self):
        interval = 1.0 / self.fps
        i = 0
        while not self._stop.is_set():
            t0   = time.time()
            jpeg = self.frames[i % len(self.frames)]
            i   += 1
            try:
                t_req = time.time()
                requests.post(f"{SERVER}/push_frame", data=jpeg,
                              headers={"Content-Type": "image/jpeg"}, timeout=2.0)
                self.latencies.append((time.time() - t_req) * 1000)
                self.sent += 1
            except Exception:
                self.errors += 1

            elapsed = time.time() - t0
            sleep_t = max(0.0, interval - elapsed)
            if sleep_t > 0:
                time.sleep(sleep_t)

    @property
    def stats(self) -> dict:
        lats = self.latencies
        return {
            "cam_id": self.cam_id,
            "sent": self.sent,
            "errors": self.errors,
            "latency_ms": {
                "mean": round(statistics.mean(lats), 2) if lats else 0,
                "p95":  round(sorted(lats)[int(len(lats) * 0.95)], 2) if len(lats) > 5 else 0,
                "max":  round(max(lats), 2) if lats else 0,
            }
        }


def _poll_status(duration: float, interval: float = 1.0) -> list[dict]:
    """주기적으로 /api/status 폴링"""
    timeline = []
    t_end = time.time() + duration
    while time.time() < t_end:
        try:
            resp = requests.get(f"{SERVER}/api/status", timeout=1.0)
            status = resp.json()
            tracks = status.get("tracks", [])
            timeline.append({
                "time": time.time(),
                "track_count": len(tracks),
                "fall_detected": any(t.get("fall_status") == "FALL!!" for t in tracks),
                "tracks": [{
                    "id": t.get("track_id"),
                    "fall": t.get("fall_status"),
                    "score": round(t.get("fall_score", 0), 3),
                    "person": t.get("person_id"),
                } for t in tracks],
            })
        except Exception:
            pass
        time.sleep(interval)
    return timeline


def run_multi_camera(cam_configs: list[dict], duration: int = 30):
    """
    cam_configs: [{"cam_id": "CAM_01", "frames": [...]}, ...]
    """
    n_cams = len(cam_configs)
    print(f"\n{'='*60}")
    print(f"[멀티 카메라 테스트] {n_cams}개 카메라 동시 스트림, {duration}초")
    for cfg in cam_configs:
        print(f"  {cfg['cam_id']}: {len(cfg['frames'])}프레임, {cfg.get('fps', 15.0)}fps")

    # 카메라 시뮬레이터 시작
    sims: list[CameraSimulator] = []
    for cfg in cam_configs:
        sim = CameraSimulator(cfg["cam_id"], cfg["frames"], fps=cfg.get("fps", 15.0))
        sims.append(sim)

    # 상태 폴러 스레드
    status_timeline = []
    poll_stop = threading.Event()

    def _poll():
        t_end = time.time() + duration + 2
        while not poll_stop.is_set() and time.time() < t_end:
            try:
                resp = requests.get(f"{SERVER}/api/status", timeout=1.0)
                status = resp.json()
                tracks = status.get("tracks", [])
                status_timeline.append({
                    "time": round(time.time(), 2),
                    "track_count": len(tracks),
                    "fall_detected": any(t.get("fall_status") == "FALL!!" for t in tracks),
                })
            except Exception:
                pass
            time.sleep(1.0)

    poll_thread = threading.Thread(target=_poll, daemon=True)

    print(f"\n  시작...")
    t0 = time.time()
    poll_thread.start()
    for sim in sims:
        sim.start()

    # 진행 표시
    for remaining in range(duration, 0, -5):
        time.sleep(5.0)
        status = {}
        try:
            r = requests.get(f"{SERVER}/api/status", timeout=1.0)
            status = r.json()
        except Exception:
            pass
        tracks = status.get("tracks", [])
        print(f"  {duration - remaining + 5}초 경과: 현재 추적 {len(tracks)}명, "
              f"낙상={any(t.get('fall_status') == 'FALL!!' for t in tracks)}")

    poll_stop.set()
    for sim in sims:
        sim.stop()

    elapsed = time.time() - t0

    # 결과 집계
    cam_stats = [sim.stats for sim in sims]
    total_sent  = sum(s["sent"] for s in cam_stats)
    total_errors = sum(s["errors"] for s in cam_stats)
    throughput  = total_sent / elapsed

    track_counts = [s["track_count"] for s in status_timeline]
    fall_events  = sum(1 for s in status_timeline if s["fall_detected"])

    result = {
        "scenario": f"{n_cams}_cameras_{duration}s",
        "duration_s": round(elapsed, 1),
        "cam_count": n_cams,
        "total_sent": total_sent,
        "total_errors": total_errors,
        "combined_throughput_fps": round(throughput, 2),
        "per_camera": cam_stats,
        "tracking": {
            "max_tracks": max(track_counts) if track_counts else 0,
            "mean_tracks": round(statistics.mean(track_counts), 1) if track_counts else 0,
            "fall_events_detected": fall_events,
        },
        "status_timeline": status_timeline,
    }

    out_path = RESULTS_DIR / f"multi_cam_{n_cams}cam_{int(time.time())}.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2))

    print(f"\n{'='*60}")
    print(f"[ 멀티 카메라 결과 ]")
    print(f"  카메라 수:  {n_cams}개")
    print(f"  총 전송:    {total_sent}프레임 ({total_errors}오류)")
    print(f"  처리량:     {throughput:.1f} fps (합산)")
    print(f"  최대 추적:  {result['tracking']['max_tracks']}명")
    print(f"  낙상 감지:  {fall_events}건")
    print(f"\n  카메라별:")
    for s in cam_stats:
        print(f"    {s['cam_id']}: {s['sent']}전송, 지연={s['latency_ms']['mean']}ms")
    print(f"\n  결과 저장: {out_path}")

    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="멀티 카메라 시뮬레이션")
    parser.add_argument("--videos", nargs="+", help="카메라별 영상 경로 목록")
    parser.add_argument("--cams", type=int, default=2, help="더미 카메라 수 (영상 없을 때)")
    parser.add_argument("--fps", type=float, default=15.0, help="카메라당 FPS")
    parser.add_argument("--duration", type=int, default=30, help="테스트 시간(초)")
    args = parser.parse_args()

    VIDEO_DIR = Path(__file__).parent.parent / "test_videos"

    if args.videos:
        cam_configs = []
        for i, vp_str in enumerate(args.videos):
            vp = Path(vp_str)
            print(f"영상 로드: {vp.name}")
            frames = load_frames(vp, max_frames=300)
            print(f"  {len(frames)}프레임")
            cam_configs.append({
                "cam_id": f"CAM_{i+1:02d}",
                "frames": frames,
                "fps": args.fps,
            })
    else:
        # 더미 프레임으로 N개 카메라 시뮬
        print(f"더미 프레임으로 {args.cams}개 카메라 시뮬레이션")
        cam_configs = []
        for i in range(args.cams):
            frames = [make_dummy_frame() for _ in range(60)]
            cam_configs.append({
                "cam_id": f"CAM_{i+1:02d}",
                "frames": frames,
                "fps": args.fps,
            })

    run_multi_camera(cam_configs, duration=args.duration)
