"""video_storage.py — 낙상 이벤트 영상 클립 로컬 저장.

낙상 감지 즉시 비블로킹 스레드를 띄워 POST_FALL_SECS 대기 후
링 버퍼를 스냅샷하여 MP4(H.264)를 인코딩하고 JSON 메타데이터를 함께 저장한다.
Supabase 변경 없이 서버 로컬 디스크에만 저장.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone

import cv2
import numpy as np

from .config import CLIP_DIR, CLIP_FPS, POST_FALL_SECS, PRE_FALL_SECS

# ffmpeg 경로 — conda 환경 포함 자동 탐색
_FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def start_clip_recording(
    pipeline_state,
    fall_time: float,
    track_id: int,
    patient_name: str | None,
    camera_no: int,
) -> None:
    """비블로킹: 낙상 감지 즉시 pre-fall 스냅샷을 찍고, 데몬 스레드에서 post-fall을 수집해 합산 인코딩."""
    # 즉시 스냅샷 — 새 프레임이 버퍼를 덮어쓰기 전에 낙상 이전 프레임을 확보
    pre_snapshot = pipeline_state.snapshot_buffer()
    threading.Thread(
        target=_encode_after_wait,
        args=(pre_snapshot, pipeline_state, fall_time, track_id, patient_name, camera_no),
        daemon=True,
        name=f"clip-t{track_id}",
    ).start()


def _encode_after_wait(
    pre_snapshot: list,
    pipeline_state,
    fall_time: float,
    track_id: int,
    patient_name: str | None,
    camera_no: int,
) -> None:
    # POST_FALL_SECS 동안 대기하며 낙상 이후 프레임 수집
    time.sleep(POST_FALL_SECS)
    post_snapshot = pipeline_state.snapshot_buffer()

    # pre: 낙상 시점 기준 PRE_FALL_SECS 이내의 이전 프레임
    pre_frames  = [(ts, jpg) for ts, jpg in pre_snapshot
                   if fall_time - PRE_FALL_SECS <= ts <= fall_time]
    # post: 낙상 시점 이후에 도착한 프레임 (post_snapshot에서 fall_time 초과분)
    post_frames = [(ts, jpg) for ts, jpg in post_snapshot if ts > fall_time]

    window = pre_frames + post_frames

    if not window:
        print(f"[Clip] track={track_id} — 프레임 없음, 건너뜀")
        return
    print(f"[Clip] track={track_id} — pre={len(pre_frames)}프레임 / post={len(post_frames)}프레임")

    first_bgr = cv2.imdecode(np.frombuffer(window[0][1], np.uint8), cv2.IMREAD_COLOR)
    if first_bgr is None:
        return
    h, w = first_bgr.shape[:2]

    os.makedirs(CLIP_DIR, exist_ok=True)
    ts_str   = datetime.fromtimestamp(fall_time, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"fall_{ts_str}_t{track_id}.mp4"
    filepath = os.path.join(CLIP_DIR, filename)
    tmp_path = filepath + ".tmp.mp4"

    # 1단계: OpenCV로 mp4v 임시 파일 생성
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(tmp_path, fourcc, CLIP_FPS, (w, h))
    if not writer.isOpened():
        print(f"[Clip] VideoWriter 열기 실패: {tmp_path}")
        return

    interval = 1.0 / CLIP_FPS
    last_ts: float | None = None
    written = 0
    for ts, jpg in window:
        if last_ts is None or (ts - last_ts) >= interval:
            bgr = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                continue
            if bgr.shape[:2] != (h, w):
                bgr = cv2.resize(bgr, (w, h))
            writer.write(bgr)
            last_ts, written = ts, written + 1
    writer.release()

    if written == 0:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return

    # 2단계: ffmpeg으로 H.264 재인코딩 (브라우저 호환 + faststart)
    ret = subprocess.run(
        [
            _FFMPEG, "-y", "-i", tmp_path,
            "-c:v", "libx264", "-preset", "fast", "-crf", "28",
            "-movflags", "+faststart",
            filepath,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        os.unlink(tmp_path)
    except OSError:
        pass

    if ret.returncode != 0 or not os.path.isfile(filepath):
        print(f"[Clip] ffmpeg 변환 실패 (returncode={ret.returncode})")
        return

    # JSON 메타데이터 사이드카 저장
    meta = {
        "fall_time":  datetime.fromtimestamp(fall_time, tz=timezone.utc).isoformat(),
        "track_id":   track_id,
        "patient":    patient_name,
        "camera_no":  camera_no,
    }
    json_path = filepath.replace(".mp4", ".json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)

    size_mb = os.path.getsize(filepath) / 1024 / 1024
    print(f"[Clip] 저장 완료: {filename} ({written}프레임, {size_mb:.1f}MB) patient={patient_name}")
