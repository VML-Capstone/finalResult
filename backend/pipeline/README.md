# pipeline/

낙상감지 + 얼굴식별 통합 파이프라인의 핵심 로직을 담은 패키지.
`unified_pipeline.py`의 진입점에서 이 패키지를 조립해 실행한다.

---

## 모듈 구조

```
pipeline/
├── config.py          # 상수, 모델 경로, 환경변수
├── models.py          # 공유 데이터클래스
├── state.py           # 스레드 안전 공유 상태 (PipelineState)
├── fall_detector.py   # 낙상 감지 모델 래퍼 (FallDetector)
├── database.py        # Supabase 연결 및 낙상 이벤트 로깅
├── face_utils.py      # IoU 계산, 얼굴 매칭 헬퍼
├── workers.py         # YOLO·낙상·얼굴 식별 워커 스레드
├── annotator.py       # 프레임 시각화 (스켈레톤, 라벨)
└── api.py             # FastAPI 앱 및 HTTP 엔드포인트
```

---

## 의존성 그래프

```
config.py
  └─▶ models.py
        ├─▶ state.py
        ├─▶ fall_detector.py
        └─▶ database.py
              └─▶ workers.py ◀─ face_utils.py
                    └─▶ (pipeline.state, fall_detector, database, face_utils)
annotator.py  ◀─ state.py, config.py
api.py        ◀─ state.py
```

순환 임포트 없음. 임포트 계층 순서대로 나열되어 있다.

---

## 모듈별 설명

### `config.py`
전역 상수와 경로를 한 곳에서 관리한다. 다른 모듈은 여기서 값을 가져온다.

| 상수 | 기본값 | 설명 |
|------|--------|------|
| `WINDOW_SIZE` | 60 | 낙상 감지 슬라이딩 윈도우 프레임 수 |
| `FALL_THRESHOLD` | 0.55 | TCN 낙상 판정 임계값 |
| `SMOOTHING_WINDOW` | 5 | 점수 평균화 윈도우 크기 |
| `SKEL_ALPHA` | 0.35 | 스켈레톤 EMA 스무딩 계수 |
| `MAX_EMBED_PER_FRAME` | 2 | 프레임당 얼굴 임베딩 최대 인원 |
| `YOLO_PATH` | `yolo26m-pose.pt` | YOLO Pose 모델 경로 |
| `LPN_PATH` | `0408new_lpn_cv_60_legacy.h5` | LPN 인코더 모델 경로 |
| `TCN_PATH` | `0408tcn_8layer_pure_ntu.h5` | TCN 분류기 모델 경로 |

환경변수 `SUPABASE_URL`, `SUPABASE_KEY`, `CAM_ID`도 여기서 읽는다.

---

### `models.py`
파이프라인 전체에서 공유되는 데이터클래스 3종.

- **`YOLOResult`** — YOLO 추론 결과 (프레임, track ID, bbox, keypoints)
- **`FallPersonState`** — 인당 낙상 상태 (status: `FALL!!` / `NORMAL` / `WAIT`, score, kpts_13)
- **`FacePersonState`** — 인당 얼굴 식별 상태 (person_id, confidence, similarity)

---

### `state.py`
`PipelineState` — 워커 스레드들이 결과를 주고받는 스레드 안전 저장소.

```python
state = PipelineState()

state.set_fall({tid: FallPersonState(...)})   # fall 워커가 쓰기
state.get_fall()                               # annotator가 읽기

state.set_face({tid: FacePersonState(...)})   # face 워커가 쓰기
state.get_face()                               # annotator가 읽기

state.push_frame(jpeg_bytes)                  # annotator가 쓰기
state.get_frame()                             # API /video_feed 가 읽기

state.get_status()                            # /api/status 응답용 dict 반환
state.toggle_skeleton()                       # 스켈레톤 표시 토글
```

---

### `fall_detector.py`
`FallDetector` — track ID별 독립 버퍼에서 LPN → TCN 순서로 낙상 점수를 계산한다.

```python
detector = FallDetector(lpn_model, tcn_model)
state = detector.update(track_id, kpts_17, bbox)  # FallPersonState 반환
detector.cleanup(active_ids)                       # 사라진 track 버퍼 해제
```

keypoints 17개 중 hip center를 합성해 13개 관절 시퀀스를 만들고,
60프레임이 쌓이면 LPN 인코딩 → TCN 분류 → 이동 평균 점수를 계산한다.

---

### `database.py`
Supabase 연결과 낙상 이벤트 DB 기록을 담당한다.

```python
client = make_supabase()              # 환경변수 없으면 None 반환
log_fall(client, track_id, state, face_states)  # danger_detections 테이블에 INSERT
```

`SUPABASE_URL` / `SUPABASE_KEY` 환경변수가 없으면 로깅만 출력하고 DB 기록은 건너뛴다.

---

### `face_utils.py`
얼굴 매칭에 필요한 순수 함수 2개.

- **`pairwise_iou(boxes)`** — NumPy 브로드캐스트로 N×N IoU 행렬 계산
- **`match_face(frame, bbox, ...)`** — 얼굴 감지 → 정렬·향상 → 임베딩 → FAISS 매칭 파이프라인. `(person_id | None, similarity)` 반환

---

### `workers.py`
3개의 워커 스레드 함수. 각각 daemon 스레드로 실행된다.

| 함수 | 입력 큐 | 역할 |
|------|---------|------|
| `run_yolo` | — | YOLO 추론·추적 → `fall_queue`, `face_queue` 에 `YOLOResult` 전달 |
| `run_fall` | `fall_queue` | `FallDetector` 로 낙상 점수 계산 → `PipelineState` 업데이트, 낙상 시 DB 기록 |
| `run_face` | `face_queue` | IoU 필터 → 임베딩 → 투표 → 충돌 해소 → `PipelineState` 업데이트 |

`run_face`의 부하 제어:
1. **Layer 1** — bbox IoU > `OVERLAP_IOU_THRESH` 인 track 쌍은 이번 프레임 임베딩 생략
2. **MAX_EMBED_PER_FRAME** — 가장 오래 임베딩 안 된 순으로 최대 2명만 처리
3. **Layer 2** — 얼굴 중심이 다른 track에 더 가까우면 매칭 거부 (`match_face` 내부)
4. **Layer 3** — 동일 `person_id`를 가진 track 중 similarity 낮은 쪽 초기화

---

### `annotator.py`
`run_annotator` — 공유 상태에서 낙상·얼굴 결과를 읽어 프레임에 시각화하고 JPEG로 압축해 `PipelineState.push_frame()`에 저장한다.

- 낙상 상태별 색상: `FALL!!` → 빨강, `NORMAL` → 초록, `WAIT` → 회색
- 스켈레톤 EMA 스무딩 (`SKEL_ALPHA`) 적용, `/api/skeleton/toggle` 로 토글 가능
- 얼굴 라벨은 `SIMILARITY_THRESH` 이상이고 `person_id` 확정 시에만 표시

`draw_corner_box` — 전체 사각형 대신 모서리 브라켓만 그리는 유틸리티 함수.

---

### `api.py`
`create_app(pipeline, latest_raw, raw_lock)` — FastAPI 앱을 생성하고 반환한다.

| 엔드포인트 | 메서드 | 설명 |
|------------|--------|------|
| `/push_frame` | POST | RPi에서 JPEG 바이너리 수신 |
| `/video_feed` | GET | MJPEG 스트림 (multipart) |
| `/api/status` | GET | 전체 track 낙상·얼굴 상태 JSON |
| `/api/objects` | GET | `/api/status` 와 동일 (프론트 호환) |
| `/api/skeleton` | GET | 스켈레톤 표시 여부 조회 |
| `/api/skeleton/toggle` | POST | 스켈레톤 표시 토글 |
| `/reset` | GET | 낙상·얼굴 상태 초기화 |

---

## 데이터 흐름

```
RPi → POST /push_frame
         │
         ▼
    latest_raw (공유 버퍼)
         │
         ▼
    run_yolo ─────────────────────────────┐
         │                                │
         ├──▶ fall_queue ──▶ run_fall     │
         │         │              │       │
         │         │         PipelineState│
         │         │              │       │
         └──▶ face_queue ──▶ run_face     │
                                  │       │
                             PipelineState│
                                  │       │
                             run_annotator◀┘
                                  │
                             push_frame (JPEG)
                                  │
                             GET /video_feed
```
