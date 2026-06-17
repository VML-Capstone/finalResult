# VML 스마트 케어 모니터링 시스템

요양원·병원 환경을 위한 실시간 환자 안전 관제 시스템입니다.  
단일 영상에서 **낙상 감지**와 **얼굴 기반 환자 식별**을 동시에 수행하고, 웹 대시보드로 결과를 제공합니다.

---

## 주요 기능

| 기능 | 설명 |
|------|------|
| **낙상 감지** | YOLO Pose → LPN → TCN 파이프라인으로 실시간 낙상 감지 및 Supabase 자동 기록 |
| **얼굴 식별** | SCRFD + AdaFace IR-50(512-dim) + FAISS로 등록된 환자를 실시간 식별 |
| **낙상 영상 클립** | 낙상 감지 시 pre-fall 5초 + post-fall 2초를 H.264 MP4로 로컬 저장 |
| **웹 푸시 알림** | VAPID 기반 Web Push로 낙상 발생 시 간호사 브라우저에 즉시 알림 |
| **통합 스트림** | 낙상 상태·환자 이름이 오버레이된 MJPEG 스트림을 웹 대시보드로 제공 |
| **실시간 CCTV** | MJPEG 스트림 기반 단일 카메라 뷰 |
| **낙상 로그** | 감지된 낙상 이벤트와 해당 환자 정보를 상태(미확인/확인중/조치완료)와 함께 조회 |
| **영상 재생** | 서버에 저장된 낙상 클립을 브라우저에서 바로 재생 |
| **환자 관리** | 환자 등록/수정/삭제 및 위험도(안정/관찰/위험) 분류 |
| **역할 기반 접근** | 관리자(admin) / 열람자(viewer) 권한 분리, 사용자 관리 |

---

## 시스템 아키텍처

```
[RPi 192.168.0.7]
  카메라 캡처
  └─ POST /push_frame (JPEG)
          │
          ▼
[서버 10.50.119.22:5001]  unified_pipeline.py
  │
  ├─ T1: YOLO Worker (run_yolo)
  │       YOLO Pose (yolo26m-pose.pt) + ByteTrack
  │       bboxes + keypoints (17점)
  │       │
  │       ├─→ fall_queue ─→ T2: FallWorker (run_fall)
  │       │                   LPN → TCN → 낙상 점수
  │       │                   MIN_FALL_FRAMES(5) 연속 초과 시 낙상 판정
  │       │                   → Supabase 기록 + 푸시 알림 + MP4 클립 저장
  │       │
  │       └─→ face_queue ─→ T3: FaceWorker (run_face)
  │                           SCRFD → AdaFace → FAISS
  │                           슬라이딩 윈도우 투표(30프레임) → 환자 식별
  │
  ├─ T4: Annotator (run_annotator)
  │       낙상 상태(bbox + 스켈레톤) + 이름 배지 합성
  │       → PipelineState (MJPEG 버퍼)
  │
  └─ FastAPI (포트 5001)
        POST /push_frame          RPi 영상 수신
        GET  /video_feed          MJPEG 스트림
        GET  /api/status          JSON 추적 상태
        GET  /api/objects         /api/status 와 동일 (프론트 호환)
        GET  /api/skeleton        스켈레톤 표시 여부
        POST /api/skeleton/toggle 스켈레톤 토글
        GET  /api/clips           낙상 클립 목록 (JSON)
        GET  /clips/{filename}    낙상 클립 MP4 파일
        GET  /photos/{id}/...     환자 프로필 사진
        POST /api/upload-photo    환자 프로필 사진 업로드
        POST /push/subscribe      Web Push 구독 등록
        POST /push/unsubscribe    Web Push 구독 해제
        GET  /reset               추적 상태 초기화

[Supabase Cloud]
  patients / danger_detections / nurses / login_logs

[Frontend 포트 3000]  Next.js 16
  /           로그인
  /home       KPI 대시보드
  /dashboard  CCTV 모니터링 (video_feed 스트림)
  /logs       낙상 감지 로그 (상태 관리 포함)
  /videos     낙상 영상 클립 재생
  /list       환자 관리
  /manage     사용자 관리 (admin 전용)
```

---

## 기술 스택

### 백엔드
| 구성 요소 | 내용 |
|-----------|------|
| Python 3.10+ | 메인 언어 |
| FastAPI + Uvicorn | REST API 서버 (포트 5001) |
| Ultralytics YOLO | yolo26m-pose.pt — 사람 검출 + 17점 포즈 추정 |
| TensorFlow / Keras | LPN(공간 인코더) + TCN(낙상 분류기) |
| NCNN | SCRFD 500M — 경량 얼굴 검출 |
| PyTorch | AdaFace IR-50 — 512-dim 얼굴 임베딩 |
| FAISS | IndexFlatIP — 코사인 유사도 기반 신원 검색 |
| pywebpush | VAPID Web Push 알림 |
| OpenCV + PIL | 이미지 처리 및 한글 텍스트 렌더링 |
| ffmpeg | 낙상 클립 H.264 재인코딩 |
| Supabase Python SDK | 데이터베이스 연동 |
| python-dotenv | `.env` 환경변수 로드 |

### 프론트엔드
| 구성 요소 | 버전 |
|-----------|------|
| Next.js | 16.2.3 |
| React | 19.2.4 |
| Supabase JS SDK | ^2.103.2 |
| lucide-react | ^1.8.0 |
| recharts | ^3.8.1 |

---

## 폴더 구조

```
yolo/
├── unified_pipeline.py          # 진입점 — 낙상감지 + 얼굴식별 통합 파이프라인
├── enroll_server.py             # 얼굴 등록 서버 (포트 8000)
│
├── backend/
│   ├── pipeline/                # 파이프라인 핵심 로직
│   │   ├── config.py            # 상수, 모델 경로, 환경변수
│   │   ├── models.py            # 공유 데이터클래스 (YOLOResult, FallPersonState, ...)
│   │   ├── state.py             # PipelineState — 스레드 안전 공유 상태
│   │   ├── fall_detector.py     # FallDetector — LPN→TCN 낙상 점수 계산
│   │   ├── workers.py           # run_yolo / run_fall / run_face 워커 스레드
│   │   ├── annotator.py         # 프레임 시각화 (스켈레톤, 라벨 오버레이)
│   │   ├── api.py               # FastAPI 앱 및 HTTP 엔드포인트
│   │   ├── database.py          # Supabase 연결 및 낙상 이벤트 로깅
│   │   ├── face_utils.py        # IoU 계산, match_face 헬퍼
│   │   ├── notifier.py          # VAPID Web Push 알림 발송
│   │   ├── video_storage.py     # 낙상 클립 MP4 저장 (pre/post 링 버퍼)
│   │   └── check_config.py      # 설정 검증 유틸
│   │
│   └── identification/          # 얼굴 식별 모듈
│       ├── config.py            # 경로 및 임계값 설정
│       ├── face_detector.py     # SCRFD 얼굴 검출
│       ├── face_embedder.py     # AdaFace / MobileFaceNet 임베딩
│       ├── image_enhancer.py    # 고령자 특화 이미지 향상 + ArcFace 정렬
│       ├── identity_matcher.py  # FAISS 신원 검색
│       ├── identity_manager.py  # 슬라이딩 윈도우 투표
│       ├── output_api.py        # SharedState, MJPEG, 한글 렌더링 (레거시)
│       └── db_utils.py          # 얼굴 DB 바이너리 포맷 유틸
│
├── frontend/                    # Next.js 프론트엔드
│   ├── app/
│   │   ├── page.js              # 로그인
│   │   ├── home/page.js         # KPI 대시보드
│   │   ├── dashboard/page.js    # CCTV 모니터링
│   │   ├── logs/page.js         # 낙상 로그 (상태 변경 포함)
│   │   ├── videos/page.js       # 낙상 클립 영상 재생
│   │   ├── list/page.js         # 환자 관리
│   │   └── manage/page.js       # 사용자 관리 (admin 전용)
│   ├── app/api/
│   │   ├── admin/users/         # 사용자 목록 조회 (서비스 키 사용)
│   │   ├── enroll-face/         # 얼굴 등록 프록시
│   │   ├── login-log/           # 로그인 감사 로그
│   │   ├── push/subscribe|unsubscribe/  # Web Push 구독
│   │   └── upload-profile/      # 환자 프로필 사진 업로드
│   ├── components/
│   │   ├── Sidebar.jsx          # 공통 사이드바
│   │   └── PushSetup.jsx        # Web Push 알림 구독 UI
│   ├── context/AuthContext.js   # Supabase 인증 컨텍스트
│   ├── utils/supabase.js        # Supabase 클라이언트
│   └── public/sw.js             # 서비스 워커 (Web Push 수신)
│
├── models/
│   ├── face/                    # 얼굴 모델 (git 제외)
│   │   ├── scrfd_500m_kps.bin/.param
│   │   ├── mobilefacenet.bin/.param
│   │   └── adaface_ir50_ms1mv2.ckpt
│   ├── fall/                    # 낙상 모델 (git 제외)
│   │   ├── 0408new_lpn_cv_60_legacy.h5
│   │   └── 0408tcn_8layer_pure_ntu.h5
│   └── pose/                    # 포즈 모델 (git 제외)
│       ├── yolo26m-pose.pt
│       └── bytetrack_elder.yaml
│
├── face_db/                     # 얼굴 임베딩 DB (git 제외)
│   ├── db.bin
│   └── labels.txt
│
├── fall_clips/                  # 낙상 영상 클립 (로컬 저장)
│   ├── fall_YYYYMMDD_HHMMSS_t{id}.mp4
│   └── fall_YYYYMMDD_HHMMSS_t{id}.json
│
├── patient_photos/              # 환자 프로필 사진
│   └── {patientId}/profile.jpg
│
├── assets/
│   └── NotoSansCJKkr.otf       # 한글 폰트
│
├── .env                         # 환경변수 (git 제외)
├── requirements.txt
└── nginx-antilia.conf           # Nginx 리버스 프록시 설정
```

---

## 설치 및 실행

### 사전 요구사항

- Python 3.10+
- Node.js 18+
- ffmpeg (낙상 클립 H.264 인코딩)
- CUDA GPU 권장 (CPU도 동작, 속도 저하)
- Supabase 프로젝트

### 1. 모델 파일 준비

```bash
# 얼굴 모델 (models/face/ 에 배치)
# InsightFace 모델 저장소에서 scrfd_500m_kps 다운로드:
cp scrfd_500m_kps.bin scrfd_500m_kps.param models/face/

# MobileFaceNet (enroll_server 폴백용)
cp mobilefacenet.bin mobilefacenet.param models/face/

# AdaFace IR-50 (없으면 MobileFaceNet으로 자동 폴백)
cp adaface_ir50_ms1mv2.ckpt models/face/

# 낙상 모델 (models/fall/ 에 배치)
cp 0408new_lpn_cv_60_legacy.h5 0408tcn_8layer_pure_ntu.h5 models/fall/

# YOLO Pose (models/pose/ 에 배치)
cp yolo26m-pose.pt bytetrack_elder.yaml models/pose/
```

### 2. Python 의존성 설치

```bash
pip install -r requirements.txt
pip install pywebpush python-dotenv  # requirements.txt에 없는 경우
```

### 3. 환경변수 설정 (.env 파일)

```bash
cat > .env << EOF
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_KEY=your-service-role-key
CAM_ID=CAM_01

# Web Push 알림 (선택)
VAPID_PUBLIC_KEY=your-vapid-public-key
VAPID_PRIVATE_KEY=your-vapid-private-key
VAPID_EMAIL=mailto:your@email.com
EOF
```

VAPID 키 생성:
```bash
python -c "from pywebpush import webpush; import py_vapid; v=py_vapid.Vapid(); v.generate_keys(); print(v.public_key, v.private_key)"
# 또는: npx web-push generate-vapid-keys
```

### 4. Supabase DB 마이그레이션

Supabase 대시보드 SQL 에디터에서 실행:

```sql
-- patients 테이블에 얼굴 DB 연동 컬럼 추가
ALTER TABLE patients
  ADD COLUMN IF NOT EXISTS face_db_name text UNIQUE;

-- danger_detections 테이블 구조 (신규 생성 시)
CREATE TABLE IF NOT EXISTS danger_detections (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  camera_no   integer,
  fall_time   timestamptz DEFAULT now(),
  patient_id  uuid REFERENCES patients(id),
  status      text DEFAULT '미확인'  -- '미확인' / '확인중' / '조치완료'
);

-- nurses 테이블 (역할 관리)
CREATE TABLE IF NOT EXISTS nurses (
  id   uuid PRIMARY KEY REFERENCES auth.users(id),
  role text DEFAULT 'viewer'  -- 'admin' / 'viewer'
);
```

### 5. 통합 파이프라인 서버 실행

```bash
# 서버 (10.50.119.22) 에서 실행
python unified_pipeline.py
```

### 6. 얼굴 등록 서버 실행 (선택)

```bash
python enroll_server.py   # 포트 8000
# 브라우저에서 http://10.50.119.22:8000 접속하여 환자 얼굴 등록
```

### 7. RPi 영상 전송

```bash
# RPi (192.168.0.7) 에서 실행
# SERVER_URL 환경변수로 서버 주소 변경 가능
SERVER_URL=http://10.50.119.22:5001/push_frame python scripts/rpi_streamer.py
```

### 8. 프론트엔드 실행

```bash
cd frontend

cat > .env.local << EOF
NEXT_PUBLIC_SUPABASE_URL=https://your-project.supabase.co
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-anon-key
SUPABASE_SERVICE_ROLE_KEY=your-service-role-key
NEXT_PUBLIC_PIPELINE_URL=http://10.50.119.22:5001
NEXT_PUBLIC_VAPID_PUBLIC_KEY=your-vapid-public-key
EOF

npm install
npm run dev   # 포트 3000
```

---

## API

### 통합 파이프라인 서버 (포트 5001)

| 메서드 | 경로 | 설명 |
|--------|------|------|
| `POST` | `/push_frame` | RPi에서 JPEG 프레임 수신 |
| `GET` | `/video_feed` | 어노테이션 MJPEG 스트림 |
| `GET` | `/api/status` | 현재 추적 상태 JSON |
| `GET` | `/api/objects` | `/api/status`와 동일 (프론트 호환) |
| `GET` | `/api/skeleton` | 스켈레톤 표시 여부 조회 |
| `POST` | `/api/skeleton/toggle` | 스켈레톤 표시 토글 |
| `GET` | `/api/clips` | 낙상 클립 목록 JSON |
| `GET` | `/clips/{filename}` | 낙상 클립 MP4 파일 서빙 |
| `GET` | `/photos/{patientId}/...` | 환자 프로필 사진 서빙 |
| `POST` | `/api/upload-photo` | 환자 프로필 사진 업로드 |
| `POST` | `/push/subscribe` | Web Push 구독 등록 |
| `POST` | `/push/unsubscribe` | Web Push 구독 해제 |
| `GET` | `/reset` | 추적 상태 초기화 |

#### `GET /api/status` 응답 예시

```json
{
  "timestamp": 1718000000.0,
  "tracks": [
    {
      "track_id": 3,
      "fall_status": "NORMAL",
      "fall_score": 0.21,
      "person_id": "홍길동",
      "confidence": 0.73,
      "similarity": 0.81,
      "bbox": [120, 80, 310, 420]
    }
  ]
}
```

#### `GET /api/clips` 응답 예시

```json
{
  "clips": [
    {
      "filename": "fall_20260513_110440_t1.mp4",
      "video_url": "/clips/fall_20260513_110440_t1.mp4",
      "fall_time": "2026-05-13T11:04:40+00:00",
      "track_id": 1,
      "patient": "홍길동",
      "camera_no": 1,
      "size_bytes": 1048576
    }
  ]
}
```

### 얼굴 등록 서버 (포트 8000)

| 메서드 | 경로 | 설명 |
|--------|------|------|
| `GET` | `/` | 등록 웹 UI |
| `POST` | `/enroll` | 이름 + 사진(3장 이상) 업로드로 얼굴 등록 |
| `GET` | `/persons` | 등록된 인물 목록 |
| `DELETE` | `/persons/{name}` | 등록 인물 삭제 |
| `POST` | `/reload` | pose_engine에 SIGUSR1 신호 → 얼굴 DB 핫리로드 |

---

## 데이터베이스 스키마 (Supabase)

### `patients`

| 컬럼 | 타입 | 설명 |
|------|------|------|
| `id` | uuid PK | 기본키 |
| `name` | text | 환자명 |
| `room` | text | 병실 |
| `status` | text | `안정` / `관찰` / `위험` |
| `doctor` | text | 담당 의사 |
| `nurse` | text | 담당 간호사 |
| `admission_date` | date | 입원일 |
| `face_db_name` | text UNIQUE | 얼굴 DB 등록 이름 (식별 연동) |

### `danger_detections`

| 컬럼 | 타입 | 설명 |
|------|------|------|
| `id` | uuid PK | 기본키 |
| `camera_no` | integer | 카메라 번호 |
| `fall_time` | timestamptz | 낙상 감지 시각 |
| `patient_id` | uuid FK | 식별된 환자 (없으면 null) |
| `status` | text | `미확인` / `확인중` / `조치완료` |

### `nurses`

| 컬럼 | 타입 | 설명 |
|------|------|------|
| `id` | uuid PK | auth.users 참조 |
| `role` | text | `admin` / `viewer` |

---

## 알고리즘

### 낙상 감지 파이프라인

```
YOLO Pose (yolo26m-pose.pt) + ByteTrack (bytetrack_elder.yaml)
  → 17점 스켈레톤 + track ID
  → 60 프레임 슬라이딩 윈도우 누적 (track별 독립 버퍼)
  → LPN (공간 인코더, 0408new_lpn_cv_60_legacy.h5)
  → TCN (시계열 분류기, 0408tcn_8layer_pure_ntu.h5)
  → 5 프레임 이동 평균 스무딩
  → 임계값 0.55 초과 & 5 프레임 연속 시 "FALL!!" 판정
      → Supabase danger_detections INSERT
      → Web Push 알림 발송
      → MP4 클립 저장 (pre-fall 5s + post-fall 2s)
```

### 얼굴 식별 파이프라인

```
Person bbox 상단 50% (하이앵글 CCTV 대응)
  → SCRFD 500M (NCNN, conf=0.35) 얼굴 검출
  → Bilateral + MSRCR + CLAHE + ArcFace 정렬 → 112×112
  → AdaFace IR-50 → 512-dim L2 정규화 임베딩
      (없으면 MobileFaceNet 128-dim 폴백)
  → FAISS IndexFlatIP 코사인 유사도 검색
      (AdaFace 임계값: 0.50 / MobileFaceNet: 0.60)
  → 슬라이딩 윈도우 투표 (30 프레임, 50% 다수결) → 환자 확정
```

부하 제어:
- **Layer 1** — IoU > 0.30 인 track 쌍은 임베딩 건너뜀 (겹침 방지)
- **MAX_EMBED_PER_FRAME 2** — 프레임당 최대 2명만 임베딩
- **Layer 2** — 얼굴 중심이 다른 track에 더 가까우면 매칭 거부
- **Layer 3** — 동일 `person_id`를 가진 track 중 similarity 낮은 쪽 초기화

### 낙상 클립 저장

낙상 판정 즉시 링 버퍼를 스냅샷(pre-fall)하고, 데몬 스레드에서 POST_FALL_SECS 후 추가 프레임(post-fall)을 수집해 H.264 MP4로 저장한다. 클립과 같은 이름의 JSON 사이드카에 메타데이터를 기록한다.

---

## 화면 구성

| 경로 | 페이지 | 설명 |
|------|--------|------|
| `/` | 로그인 | Supabase 인증 (이메일/비밀번호) |
| `/home` | KPI 대시보드 | 총 환자 수, 고위험, 활성 카메라, 당일 낙상 건수 |
| `/dashboard` | CCTV 모니터링 | 통합 스트림 (`/video_feed`) + 스켈레톤 토글 |
| `/logs` | 낙상 로그 | `danger_detections` 조회, 상태(미확인/확인중/조치완료) 변경 |
| `/videos` | 낙상 클립 | 서버 저장 MP4 클립 목록 및 브라우저 재생 |
| `/list` | 환자 관리 | 환자 목록, 모달로 추가/수정/삭제, 프로필 사진 업로드 |
| `/manage` | 사용자 관리 | 간호사/의사 계정 추가·삭제, 역할 변경 (admin 전용) |

---

## 성능 테스트 (캡스톤 발표용)

### 지연 테스트 — 멀티 카메라 × 다중 객체 매트릭스

```bash
# 파이프라인 먼저 실행
python unified_pipeline.py &

# 전체 시나리오 실행 (~25분, 시나리오 7개 × 30초 + 쿨다운)
python scripts/test_latency_matrix.py

# 특정 시나리오만
python scripts/test_latency_matrix.py --scenario 4cam_100obj

# 시나리오 목록 확인
python scripts/test_latency_matrix.py --list
```

| 시나리오 | 카메라 | 동시 스트림 | fps | 총 목표 fps |
|---|---|---|---|---|
| `1cam_1obj` | 1 | 1 | 15 | 15 |
| `1cam_10obj` | 1 | 10 | 15 | 150 |
| `2cam_10obj` | 2 | 10 | 15 | 150 |
| `2cam_50obj` | 2 | 50 | 10 | 500 |
| `4cam_10obj` | 4 | 10 | 15 | 150 |
| `4cam_50obj` | 4 | 50 | 10 | 500 |
| `4cam_100obj` | 4 | 100 | 8 | 800 |

결과는 `test_results/` 에 저장됩니다.
- `latency_matrix_{ts}.json` — 전체 raw 데이터
- `latency_summary_{ts}.csv` — 발표용 요약 테이블 (Excel/Sheets 바로 붙여넣기 가능)

**측정 지표**: HTTP push_frame 레이턴시 (p50/p95/p99/max), 실제 처리량 (fps), HTTP 드롭률, 시스템 CPU/메모리, /api/status 응답 지연

> 더미 프레임 사용 — 낙상/얼굴 처리 부하는 미포함. 실제 영상으로 테스트 시 `--video` 옵션 사용 (향후 확장).

---

## 라이선스

본 프로젝트는 학술 및 연구 목적으로 개발되었습니다.
