from pathlib import Path

BASE_DIR = Path(__file__).parent.parent.parent

# ── 모델 경로 ──────────────────────────────────────────────────────────────────
MODELS_DIR     = BASE_DIR / "models/face"
SCRFD_PARAM    = str(MODELS_DIR / "scrfd_500m_kps.param")
SCRFD_BIN      = str(MODELS_DIR / "scrfd_500m_kps.bin")
MFACENET_PARAM = str(MODELS_DIR / "mobilefacenet.param")
MFACENET_BIN   = str(MODELS_DIR / "mobilefacenet.bin")
PERSON_MODEL   = str(BASE_DIR / "models/pose/yolo26m-pose.pt")

# ── 얼굴 DB (enroll_server.py 와 공유) ────────────────────────────────────────
DB_DIR    = BASE_DIR / "face_db"
DB_BIN    = str(DB_DIR / "db.bin")
DB_LABELS = str(DB_DIR / "labels.txt")

# ── 검출 임계값 ────────────────────────────────────────────────────────────────
PERSON_CONF = 0.45
SCRFD_INPUT = 160
FACE_CONF   = 0.50
FACE_NMS    = 0.40
FACE_MIN_PX = 40       # 최소 얼굴 크기 (픽셀)

# ── AdaFace ───────────────────────────────────────────────────────────────────
# adaface_ir50_ms1mv2.ckpt 또는 adaface_ir50_webface4m.ckpt 를 여기에 놓으면 자동 로드
ADAFACE_CKPT    = str(MODELS_DIR / "adaface_ir50_ms1mv2.ckpt")
ADAFACE_LAYERS  = 50       # 18 / 50 / 100

# ── 임베딩 ────────────────────────────────────────────────────────────────────
# AdaFace: 512, MobileFaceNet: 128. face_embedder가 로드 후 이 값을 덮어씀
EMBEDDING_DIM = 512

# ── 매칭 ──────────────────────────────────────────────────────────────────────
ADAFACE_SIMILARITY_THRESH  = 0.50   # AdaFace IR-50 (512-dim)
MFACENET_SIMILARITY_THRESH = 0.60   # MobileFaceNet (128-dim)

# ── 추적 & 신원 관리 ──────────────────────────────────────────────────────────
EMBED_INTERVAL     = 15    # N 프레임마다 얼굴 임베딩 수행

VOTE_WINDOW        = 30    # 슬라이딩 윈도우 크기 (프레임)
VOTE_RATIO         = 0.50  # 다수결 비율 임계값
OVERLAP_IOU_THRESH = 0.30  # 이 이상 겹치면 두 track 모두 임베딩 건너뜀

# ── 이미지 향상 ────────────────────────────────────────────────────────────────
CLAHE_CLIP = 2.0
CLAHE_TILE = (8, 8)

# CCTV 고령자 환경 설정
FACE_CONF_ELDER = 0.35          # 주름 오인식 방지를 위한 낮춘 감지 임계값
HEAD_REGION_RATIO = 0.50        # person bbox 상단 비율 (하이앵글 CCTV 기준)
MIN_LAPLACIAN = 40.0            # 임베딩 최소 선명도 (낮춰서 흐릿한 고령자 얼굴도 허용)

# CodeFormer 경량 모델 경로 (선택적, 없으면 MSRCR 파이프라인 사용)
CODEFORMER_CKPT = str(MODELS_DIR / "codeformer.pth")

# ── 출력 API ──────────────────────────────────────────────────────────────────
API_HOST = "0.0.0.0"
API_PORT = 5010

# ArcFace 표준 기준점 (112×112 정렬 얼굴용)
import numpy as np
ARCFACE_DST = np.array([
    [38.29, 51.69], [73.53, 51.50], [56.02, 71.74],
    [41.55, 92.37], [70.73, 92.38],
], dtype=np.float32)
