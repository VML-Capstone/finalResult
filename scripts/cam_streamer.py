#!/usr/bin/env python3
"""
USB 카메라 → 파이프라인 서버 스트리머

사용법:
  python scripts/cam_streamer.py --cam 1 --device 0   # /dev/video0 → cam=1 (메인 파이프라인)
  python scripts/cam_streamer.py --cam 2 --device 2   # /dev/video2 → cam=2 (raw 스트림)
  python scripts/cam_streamer.py --cam 1 --device 0 --fps 15 --server http://10.50.119.22:5001
"""
import argparse
import sys
import time

import cv2
import requests

def stream(device: int, cam_id: str, server: str, fps: float, width: int, height: int):
    cap = cv2.VideoCapture(device)
    if not cap.isOpened():
        print(f"[오류] 카메라 장치 {device} 열기 실패")
        sys.exit(1)

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)

    url = f"{server.rstrip('/')}/push_frame?cam={cam_id}"
    interval = 1.0 / fps
    sent = 0
    errors = 0
    t_start = time.time()
    print(f"[cam_streamer] /dev/video{device} → {url}  ({fps}fps)")

    while True:
        t0 = time.time()
        ret, frame = cap.read()
        if not ret:
            print("[경고] 프레임 읽기 실패, 재시도...")
            time.sleep(0.1)
            continue

        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        jpeg = buf.tobytes()

        try:
            requests.post(url, data=jpeg,
                          headers={"Content-Type": "image/jpeg"}, timeout=2.0)
            sent += 1
        except Exception as e:
            errors += 1
            if errors % 30 == 1:
                print(f"[cam{cam_id}] 전송 오류: {e}")

        elapsed = time.time() - t_start
        if elapsed >= 60.0 and sent > 0:
            print(f"[cam{cam_id}] {sent / elapsed:.1f} fps 전송 중 (오류 {errors}건)")
            sent = 0; errors = 0; t_start = time.time()

        sleep_t = interval - (time.time() - t0)
        if sleep_t > 0:
            time.sleep(sleep_t)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="USB 카메라 스트리머")
    parser.add_argument("--device", type=int, default=0,       help="카메라 장치 번호 (기본 0, /dev/video0)")
    parser.add_argument("--cam",    type=str, default="1",     help="파이프라인 카메라 ID (기본 1)")
    parser.add_argument("--fps",    type=float, default=15.0,  help="전송 FPS (기본 15)")
    parser.add_argument("--width",  type=int, default=640,     help="해상도 너비 (기본 640)")
    parser.add_argument("--height", type=int, default=480,     help="해상도 높이 (기본 480)")
    parser.add_argument("--server", type=str, default="http://10.50.119.22:5001",
                        help="파이프라인 서버 URL")
    args = parser.parse_args()

    stream(args.device, args.cam, args.server, args.fps, args.width, args.height)
