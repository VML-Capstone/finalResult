"""unified_pipeline.py — 낙상감지 + 얼굴식별 통합 파이프라인 (멀티카메라)

실행:
  python unified_pipeline.py

카메라 스트리머 (별도 터미널):
  CAM_INDEX=0 CAM_ID=1 python scripts/rpi_streamer.py
  CAM_INDEX=2 CAM_ID=2 python scripts/rpi_streamer.py

환경변수:
  SUPABASE_URL  Supabase 프로젝트 URL
  SUPABASE_KEY  Supabase service role key
  NUM_CAMS      파이프라인을 구동할 카메라 수 (기본 2)
"""
from __future__ import annotations

import os
import queue
import signal
import threading
from pathlib import Path

os.environ.setdefault("TF_USE_LEGACY_KERAS", "1")
import tensorflow as tf

_gpus = tf.config.list_physical_devices("GPU")
for _g in _gpus:
    try:
        tf.config.experimental.set_memory_growth(_g, True)
    except RuntimeError:
        pass

import uvicorn
from ultralytics import YOLO

from backend.pipeline.annotator import run_annotator
from backend.pipeline.api import create_app
from backend.pipeline.config import LPN_PATH, TCN_PATH, YOLO_PATH
from backend.pipeline.database import make_supabase
from backend.pipeline.fall_detector import FallDetector
from backend.pipeline.state import PipelineState
from backend.pipeline.workers import run_face, run_fall, run_yolo


def _start_cam_pipeline(
    cam_id: str,
    yolo_model,
    lpn_model,
    tcn_model,
    face_det,
    enhancer,
    embedder,
    matcher,
    supabase,
) -> tuple[PipelineState, list, threading.RLock]:
    """카메라 하나에 대한 전체 파이프라인을 생성하고 스레드를 시작한다."""
    from backend.identification.identity_manager import IdentityManager

    pipeline      = PipelineState()
    fall_detector = FallDetector(lpn_model, tcn_model)
    id_mgr        = IdentityManager()
    fall_queue    = queue.Queue(maxsize=30)
    face_queue    = queue.Queue(maxsize=30)
    latest_raw    = [None]
    raw_lock      = threading.RLock()
    latest_frame  = [None]
    frame_lock    = threading.RLock()

    threads = [
        threading.Thread(
            target=run_yolo,
            args=(yolo_model, pipeline,
                  latest_raw, raw_lock,
                  latest_frame, frame_lock,
                  fall_queue, face_queue),
            daemon=True, name=f"yolo-{cam_id}",
        ),
        threading.Thread(
            target=run_fall,
            args=(fall_detector, fall_queue, pipeline, supabase),
            daemon=True, name=f"fall-{cam_id}",
        ),
        threading.Thread(
            target=run_face,
            args=(face_det, enhancer, embedder, matcher, id_mgr,
                  face_queue, pipeline),
            daemon=True, name=f"face-{cam_id}",
        ),
        threading.Thread(
            target=run_annotator,
            args=(pipeline, latest_frame, frame_lock),
            daemon=True, name=f"annotator-{cam_id}",
        ),
    ]
    for t in threads:
        t.start()
        print(f"   🟢 {t.name} 시작")

    return pipeline, latest_raw, raw_lock


if __name__ == "__main__":
    NUM_CAMS = int(os.environ.get("NUM_CAMS", 2))

    print("=" * 60)
    print(f" 통합 파이프라인 — 낙상감지 + 얼굴식별  ({NUM_CAMS}카메라)")
    print("=" * 60)

    print("📦 [1/3] TF 모델 로딩...")
    lpn_model = tf.keras.models.load_model(LPN_PATH, compile=False)
    tcn_model = tf.keras.models.load_model(TCN_PATH, compile=False)
    print("   ✅ LPN / TCN 완료")

    print("📦 [2/3] 얼굴 식별 모듈 로딩...")
    from backend.identification.face_detector    import FaceDetector
    from backend.identification.face_embedder    import FaceEmbedder
    from backend.identification.image_enhancer   import ImageEnhancer
    from backend.identification.identity_matcher import IdentityMatcher

    face_det = FaceDetector()
    enhancer = ImageEnhancer()
    embedder = FaceEmbedder()
    matcher  = IdentityMatcher(embedder=embedder)
    print("   ✅ 얼굴 식별 완료")

    supabase = make_supabase()

    # ── 카메라별 YOLO 로딩 및 파이프라인 시작 ──────────────────────────────
    print(f"📦 [3/3] YOLO Pose 로딩 ({NUM_CAMS}개)...")
    cam_pipelines: dict[str, tuple] = {}
    for i in range(1, NUM_CAMS + 1):
        cam_id = str(i)
        print(f"   🔄 YOLO cam{cam_id} 로딩...")
        yolo = YOLO(YOLO_PATH)
        print(f"   ✅ YOLO cam{cam_id} 완료")
        print(f"   🚀 cam{cam_id} 파이프라인 시작...")
        pipeline, latest_raw, raw_lock = _start_cam_pipeline(
            cam_id, yolo, lpn_model, tcn_model,
            face_det, enhancer, embedder, matcher, supabase,
        )
        cam_pipelines[cam_id] = (pipeline, latest_raw, raw_lock)

    app = create_app(cam_pipelines, supabase)

    # ── SIGUSR1: 얼굴 DB 즉시 리로드 ──────────────────────────────────────
    def _on_sigusr1(signum, frame):
        print("[SIGUSR1] 얼굴 DB 리로드 요청 수신")
        matcher.reload()

    signal.signal(signal.SIGUSR1, _on_sigusr1)

    _PID_FILE = Path("pose_engine.pid")
    _PID_FILE.write_text(str(os.getpid()))
    print(f"   📄 PID 파일 기록: {_PID_FILE} (pid={os.getpid()})")

    import logging

    class _SuppressPushFrame(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            return "/push_frame" not in record.getMessage()

    logging.getLogger("uvicorn.access").addFilter(_SuppressPushFrame())

    print(f"\n🌐 서버 시작: http://0.0.0.0:5001")
    for i in range(1, NUM_CAMS + 1):
        cid = str(i)
        print(f"   /video_feed/{cid}   — cam{cid} MJPEG 스트림")
        print(f"   /api/status/{cid}   — cam{cid} JSON 상태")
    print(f"   /video_feed         — cam1 (하위 호환)")
    print(f"   /api/status         — cam1 (하위 호환)")
    print(f"   /push_frame?cam=N   — 카메라 프레임 수신 (N=1~{NUM_CAMS})")

    try:
        uvicorn.run(app, host="0.0.0.0", port=5001, workers=1)
    finally:
        _PID_FILE.unlink(missing_ok=True)
