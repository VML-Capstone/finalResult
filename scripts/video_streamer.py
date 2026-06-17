"""
video_streamer.py — 로컬 영상 파일을 서버의 /push_frame 엔드포인트로 전송

사용법:
  python scripts/video_streamer.py 환자\ 낙상.mp4
  python scripts/video_streamer.py 환자\ 낙상.mp4 --cam 1 --fps 15
  python scripts/video_streamer.py 환자\ 낙상.mp4 --server http://localhost:5001 --loop
  python scripts/video_streamer.py 환자\ 낙상.mp4 --cam 1 --location "병실 1"

옵션:
  --cam      cam_id (기본 1)
  --location 카메라 설치 위치 (예: "병실 1", "복도") — 대시보드 레이블로 표시됨
  --fps      전송 FPS (기본: 영상 원본 FPS)
  --quality  JPEG 품질 0-100 (기본 80)
  --server   서버 URL (기본 http://localhost:5001)
  --loop     영상 끝나면 처음부터 반복
  --speed    재생 배속 (기본 1.0, 예: 2.0이면 2배속)
"""
from __future__ import annotations

import argparse
import sys
import time

import cv2
import requests


def stream_video(
    video_path: str,
    cam_id: str = "1",
    location: str = "",
    fps: float | None = None,
    quality: int = 80,
    server_url: str = "http://localhost:5001",
    loop: bool = False,
    speed: float = 1.0,
) -> None:
    push_url = f"{server_url.rstrip('/')}/push_frame?cam={cam_id}"
    if location:
        from urllib.parse import quote
        push_url += f"&location={quote(location)}"
    print(f"[DEBUG] cam_id={cam_id!r}  location={location!r}")
    encode_params = [cv2.IMWRITE_JPEG_QUALITY, quality]
    session = requests.Session()

    while True:
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            print(f"[오류] 영상 파일을 열 수 없습니다: {video_path}", file=sys.stderr)
            return

        src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        target_fps = (fps if fps else src_fps) * speed
        interval = 1.0 / target_fps

        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        duration = total / src_fps if src_fps > 0 else 0
        print(
            f"[video_streamer] {video_path}\n"
            f"  → {push_url}\n"
            f"  원본: {src_fps:.1f}fps  전송: {target_fps:.1f}fps  "
            f"총 {total}프레임 ({duration:.1f}초)"
        )

        sent = errors = 0
        t_start = t_stat = time.time()

        while True:
            t0 = time.time()
            ret, frame = cap.read()
            if not ret:
                break

            _, jpeg = cv2.imencode(".jpg", frame, encode_params)
            data = jpeg.tobytes()

            try:
                resp = session.post(
                    push_url,
                    data=data,
                    headers={"Content-Type": "image/jpeg"},
                    timeout=2.0,
                )
                if sent == 0:
                    print(f"[DEBUG] 첫 프레임 서버 응답: {resp.status_code} {resp.text[:120]}")
                if resp.status_code == 200:
                    sent += 1
                else:
                    errors += 1
                    if errors <= 3:
                        print(f"[경고] 서버 거부: {resp.status_code} {resp.text[:120]}")
            except Exception as e:
                errors += 1
                if errors <= 5:
                    print(f"[경고] 전송 실패: {e}")

            now = time.time()
            if now - t_stat >= 10.0:
                elapsed = now - t_start
                print(
                    f"  {sent}프레임 전송 완료 | {sent/elapsed:.1f}fps | 오류 {errors}회"
                )
                t_stat = now

            elapsed_loop = time.time() - t0
            sleep_t = interval - elapsed_loop
            if sleep_t > 0:
                time.sleep(sleep_t)

        cap.release()
        elapsed_total = time.time() - t_start
        print(f"[완료] {sent}프레임 전송  오류 {errors}회  소요 {elapsed_total:.1f}초")

        if not loop:
            break
        print("[반복] 영상 처음부터 재시작...")


def main() -> None:
    parser = argparse.ArgumentParser(description="로컬 영상 파일을 파이프라인 서버로 스트리밍")
    parser.add_argument("video", help="영상 파일 경로")
    parser.add_argument("--cam",      default="1",                   help="cam_id (기본 1)")
    parser.add_argument("--location", default="",                   help="카메라 설치 위치 (예: '병실 1')")
    parser.add_argument("--fps",      type=float, default=None,     help="전송 FPS (기본: 원본)")
    parser.add_argument("--quality",  type=int,   default=80,       help="JPEG 품질 (기본 80)")
    parser.add_argument("--server",   default="http://localhost:5001", help="서버 URL")
    parser.add_argument("--loop",     action="store_true",          help="반복 재생")
    parser.add_argument("--speed",    type=float, default=1.0,      help="재생 배속 (기본 1.0)")
    args = parser.parse_args()

    stream_video(
        video_path=args.video,
        cam_id=args.cam,
        location=args.location,
        fps=args.fps,
        quality=args.quality,
        server_url=args.server,
        loop=args.loop,
        speed=args.speed,
    )


if __name__ == "__main__":
    main()
