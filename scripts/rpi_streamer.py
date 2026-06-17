"""
rpi_streamer.py — USB 웹캠 N대를 서버의 /push_frame 엔드포인트로 전송

사용법:
  # 카메라 2대 (device 0 → cam_id 1, device 2 → cam_id 2)
  python scripts/rpi_streamer.py --cams 0:1 2:2

  # 카메라 4대
  python scripts/rpi_streamer.py --cams 0:1 2:2 4:3 6:4

  # 서버 URL 지정
  python scripts/rpi_streamer.py --cams 0:1 2:2 --server http://10.50.119.22:5001

  # FPS / 품질 조정
  python scripts/rpi_streamer.py --cams 0:1 2:2 --fps 15 --quality 75

환경변수 (CLI보다 우선순위 낮음):
  CAM_CONFIGS   쉼표 구분 "device:cam_id" 목록  예) 0:1,2:2
  SERVER_URL    서버 주소
  CAM_FPS       전송 FPS
  QUALITY       JPEG 품질 (0-100)
"""
from __future__ import annotations

import argparse
import os
import threading
import time
from dataclasses import dataclass

import cv2
import requests


@dataclass
class CamConfig:
    device: int
    cam_id: str
    fps: float
    quality: int
    server_url: str


class CameraWorker:
    """단일 카메라의 캡처 + 서버 푸시를 담당."""

    def __init__(self, cfg: CamConfig) -> None:
        self.cfg        = cfg
        self._latest:   bytes | None = None
        self._lock      = threading.Lock()
        self._push_url  = f"{cfg.server_url.rstrip('/')}/push_frame?cam={cfg.cam_id}"
        self._session   = requests.Session()
        self._stop      = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        for target, name in [
            (self._capture_loop, f"capture-cam{self.cfg.cam_id}"),
            (self._push_loop,    f"push-cam{self.cfg.cam_id}"),
        ]:
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        print(f"[cam{self.cfg.cam_id}] 시작 (/dev/video{self.cfg.device} → {self._push_url}  {self.cfg.fps}fps)")

    def stop(self) -> None:
        self._stop.set()

    def join(self) -> None:
        for t in self._threads:
            t.join()

    # ── 내부 루프 ──────────────────────────────────────────────────────────
    def _capture_loop(self) -> None:
        cap = cv2.VideoCapture(self.cfg.device, cv2.CAP_V4L2)
        if not cap.isOpened():
            print(f"[cam{self.cfg.cam_id}] 오류: /dev/video{self.cfg.device} 열기 실패")
            return

        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH,  1920)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        cap.set(cv2.CAP_PROP_FPS,          30)
        cap.set(cv2.CAP_PROP_BUFFERSIZE,   1)

        encode_params = [cv2.IMWRITE_JPEG_QUALITY, self.cfg.quality]
        while not self._stop.is_set():
            ret, frame = cap.read()
            if not ret:
                time.sleep(0.01)
                continue
            _, jpeg = cv2.imencode(".jpg", frame, encode_params)
            with self._lock:
                self._latest = jpeg.tobytes()

        cap.release()

    def _push_loop(self) -> None:
        interval = 1.0 / self.cfg.fps
        sent = errors = 0
        t_stat = time.time()

        while not self._stop.is_set():
            t0 = time.time()

            with self._lock:
                frame = self._latest

            if frame is None:
                time.sleep(0.01)
                continue

            try:
                self._session.post(
                    self._push_url,
                    data=frame,
                    headers={"Content-Type": "image/jpeg"},
                    timeout=2.0,
                )
                sent += 1
            except Exception as e:
                errors += 1
                if errors % 60 == 1:
                    print(f"[cam{self.cfg.cam_id}] 전송 오류: {e}")

            elapsed = time.time() - t_stat
            if elapsed >= 60.0 and sent > 0:
                print(f"[cam{self.cfg.cam_id}] {sent / elapsed:.1f} fps (오류 {errors}건)")
                sent = errors = 0
                t_stat = time.time()

            sleep_t = interval - (time.time() - t0)
            if sleep_t > 0:
                time.sleep(sleep_t)


def parse_cam_specs(specs: list[str]) -> list[tuple[int, str]]:
    """["0:1", "2:2"] → [(0, "1"), (2, "2")]"""
    result = []
    for spec in specs:
        parts = spec.split(":")
        if len(parts) != 2:
            raise ValueError(f"카메라 형식 오류: '{spec}' (올바른 형식: device:cam_id, 예) 0:1)")
        result.append((int(parts[0]), parts[1]))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="USB 웹캠 N대를 파이프라인 서버로 스트리밍",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="예시:\n  python scripts/rpi_streamer.py --cams 0:1 2:2\n  python scripts/rpi_streamer.py --cams 0:1 2:2 4:3 --fps 15",
    )
    parser.add_argument(
        "--cams", nargs="+", metavar="DEVICE:CAM_ID",
        help="카메라 목록 (device_index:cam_id). 예) 0:1 2:2",
    )
    parser.add_argument("--server",  default=None, help="서버 URL (기본 http://10.50.119.22:5001)")
    parser.add_argument("--fps",     type=float, default=None, help="전송 FPS (기본 15)")
    parser.add_argument("--quality", type=int,   default=None, help="JPEG 품질 0-100 (기본 80)")
    args = parser.parse_args()

    # CLI → 환경변수 → 기본값 순으로 적용
    server_url = args.server  or os.environ.get("SERVER_URL", "http://10.50.119.22:5001")
    fps        = args.fps     or float(os.environ.get("CAM_FPS", 15))
    quality    = args.quality or int(os.environ.get("QUALITY", 80))

    # 카메라 목록 결정
    raw_specs: list[str] = []
    if args.cams:
        raw_specs = args.cams
    elif os.environ.get("CAM_CONFIGS"):
        raw_specs = os.environ["CAM_CONFIGS"].split(",")
    else:
        # 하위 호환: 단일 카메라 환경변수
        device = int(os.environ.get("CAM_INDEX", 0))
        cam_id = os.environ.get("CAM_ID", "1")
        raw_specs = [f"{device}:{cam_id}"]

    try:
        cam_specs = parse_cam_specs(raw_specs)
    except ValueError as e:
        print(f"[오류] {e}")
        raise SystemExit(1)

    workers = [
        CameraWorker(CamConfig(
            device=device, cam_id=cam_id,
            fps=fps, quality=quality, server_url=server_url,
        ))
        for device, cam_id in cam_specs
    ]

    print(f"[rpi_streamer] {len(workers)}대 카메라 시작  →  {server_url}")
    for w in workers:
        w.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[rpi_streamer] 종료 중...")
        for w in workers:
            w.stop()


if __name__ == "__main__":
    main()
