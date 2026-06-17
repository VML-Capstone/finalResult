from __future__ import annotations

import os
from pathlib import Path

_BASE = Path(__file__).parent.parent.parent

# .env 파일 로드 (Supabase 설정 등)
try:
    from dotenv import load_dotenv
    load_dotenv(_BASE / ".env")
except ImportError:
    # dotenv가 없으면 시스템 환경변수에 의존
    pass

YOLO_PATH      = str(_BASE / "models/pose/yolo26m-pose.pt")
LPN_PATH       = str(_BASE / "models/fall/0408new_lpn_cv_60_legacy.h5")
TCN_PATH       = str(_BASE / "models/fall/0408tcn_8layer_pure_ntu.h5")
BYTETRACK_CFG  = str(_BASE / "models/pose/bytetrack_elder.yaml")

WINDOW_SIZE      = 60
FALL_THRESHOLD   = 0.65
SMOOTHING_WINDOW = 8
MIN_FALL_FRAMES  = 10     # 연속으로 이 횟수 이상 임계값 초과해야 낙상 판정
SKEL_ALPHA       = 0.35   # EMA 스무딩 계수 (낮을수록 부드러움)

# ─── 기하학적 오탐지 필터 ──────────────────────────────────────────────────────
ASPECT_RATIO_MIN  = 0.65  # bbox width/height 최솟값 (이 미만 = 서있는 상태)
HEAD_HIP_RATIO    = 0.85  # 머리 y < 엉덩이 y * 이 값이면 서있는 상태
SHOULDER_TILT_MAX = 0.15  # 어깨 수직 차이 / 프레임 높이 한계

# ─── 낙상 감지 Cooldown ────────────────────────────────────────────────────────
FALL_COOLDOWN_SECS = 60   # 낙상 감지 후 동일 track에 대한 재알람 억제 시간(초)

MAX_EMBED_PER_FRAME = 2   # 프레임당 얼굴 임베딩 최대 인원

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")
CAM_ID       = os.environ.get("CAM_ID", "CAM_01")

VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY")
VAPID_PUBLIC_KEY  = os.environ.get("VAPID_PUBLIC_KEY")
VAPID_EMAIL       = os.environ.get("VAPID_EMAIL", "mailto:emforhs033@gmail.com")

SKELETON_MAP = [
    (0, 1), (0, 2), (1, 2), (1, 3), (3, 5), (2, 4), (4, 6),
    (0, 7), (0, 8), (7, 8), (7, 9), (9, 11), (8, 10), (10, 12),
]

# ─── 낙상 영상 클립 ────────────────────────────────────────────────────────────
CLIP_DIR       = str(_BASE / "fall_clips")

# ─── 환자 프로필 사진 ──────────────────────────────────────────────────────────
PHOTOS_DIR     = str(_BASE / "patient_photos")
PRE_FALL_SECS  = 5.0   # 낙상 이전 보존할 초
POST_FALL_SECS = 2.0    # 낙상 이후 수집할 초
CLIP_FPS       = 10.0   # 출력 영상 FPS
