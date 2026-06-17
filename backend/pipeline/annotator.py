from __future__ import annotations

import threading
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

from ..identification import config as id_cfg
from ..identification.output_api import _get_font

from .state import PipelineState


def draw_corner_box(img: np.ndarray, x1: int, y1: int, x2: int, y2: int,
                    color: tuple, thickness: int = 2,
                    corner_ratio: float = 0.2) -> None:
    """사각형 모서리 브라켓만 그린다 (전체 테두리 대신)."""
    w  = x2 - x1
    h  = y2 - y1
    cx = max(12, int(w * corner_ratio))
    cy = max(12, int(h * corner_ratio))

    corners = [
        ((x1, y1), (x1 + cx, y1), (x1, y1 + cy)),
        ((x2, y1), (x2 - cx, y1), (x2, y1 + cy)),
        ((x1, y2), (x1 + cx, y2), (x1, y2 - cy)),
        ((x2, y2), (x2 - cx, y2), (x2, y2 - cy)),
    ]
    for origin, h_end, v_end in corners:
        cv2.line(img, origin, h_end, color, thickness)
        cv2.line(img, origin, v_end, color, thickness)


def _freeze_overlapping(live: dict[int, tuple],
                         stable: dict[int, tuple]) -> dict[int, tuple]:
    """겹치는 track 쌍의 bbox를 겹치기 전 마지막 안정 위치로 동결한다.
    겹치지 않는 track은 stable 캐시를 갱신한다."""
    if len(live) < 2:
        stable.update(live)
        return live

    tids  = list(live.keys())
    boxes = np.array([live[t] for t in tids], dtype=np.float32)

    # pairwise IoU (벡터 연산)
    x1 = np.maximum(boxes[:, None, 0], boxes[None, :, 0])
    y1 = np.maximum(boxes[:, None, 1], boxes[None, :, 1])
    x2 = np.minimum(boxes[:, None, 2], boxes[None, :, 2])
    y2 = np.minimum(boxes[:, None, 3], boxes[None, :, 3])
    inter = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    area  = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    union = area[:, None] + area[None, :] - inter
    iou   = np.where(union > 0, inter / union, 0.0)
    np.fill_diagonal(iou, 0)

    overlap = set()
    for i in range(len(tids)):
        for j in range(i + 1, len(tids)):
            if iou[i, j] > 0.25:
                overlap.add(tids[i])
                overlap.add(tids[j])

    result: dict[int, tuple] = {}
    for tid, bbox in live.items():
        if tid in overlap:
            result[tid] = stable.get(tid, bbox)  # 겹치면 마지막 안정 위치 사용
        else:
            stable[tid] = bbox                    # 안정 위치 갱신
            result[tid] = bbox
    return result


def run_annotator(pipeline: PipelineState,
                  latest_frame: list, frame_lock: threading.RLock) -> None:
    last_frame_id = -1
    stable_pos: dict[int, tuple] = {}  # tid별 마지막 비겹침 bbox (ID flip 방지용)

    while True:
        with frame_lock:
            val = latest_frame[0]
        if val is None:
            time.sleep(0.01)
            continue

        frame, frame_id = val
        if frame_id <= last_frame_id:
            time.sleep(0.005)
            continue
        last_frame_id = frame_id

        out    = frame.copy()
        fall_s = pipeline.get_fall()
        face_s = pipeline.get_face()

        # live_tracks: YOLO 직후 위치 (지연 없음)
        # 겹치는 track은 마지막 안정 위치로 동결해 ID swap 시각 아티팩트 방지
        raw_live    = pipeline.get_live_tracks()
        live_tracks = _freeze_overlapping(raw_live, stable_pos)

        # 사라진 track은 stable_pos에서도 제거
        for tid in list(stable_pos):
            if tid not in raw_live:
                stable_pos.pop(tid, None)

        # 모든 track에 대해 박스 먼저 그리기
        # live_tracks에 없는 tid는 YOLO가 더 이상 감지 못한 것 → 잔상 방지를 위해 스킵
        for tid, fs in fall_s.items():
            if tid not in live_tracks:
                continue  # YOLO 미감지 track은 그리지 않음 (잔상 제거)

            if fs.status == "FALL!!":
                color = (0, 0, 255)
            elif fs.status == "NORMAL":
                color = (0, 255, 0)
            else:
                color = (150, 150, 150)

            x1, y1, x2, y2 = live_tracks[tid]
            draw_corner_box(out, x1, y1, x2, y2, color, thickness=3)

        # 한글 텍스트 및 Unknown 레이블 렌더링
        labels_to_draw = []
        rendered_tids: set[int] = set()

        # 1. 얼굴 인식된 정보 수집 (live_tracks에 없으면 스킵)
        for tid, fc in face_s.items():
            if tid in rendered_tids or tid not in live_tracks: continue
            rendered_tids.add(tid)
            bbox = live_tracks[tid]
            if fc.person_id and (fc.similarity == 0 or fc.similarity >= id_cfg.ADAFACE_SIMILARITY_THRESH):
                labels_to_draw.append((bbox, fc.person_id, (0, 180, 0)))
            else:
                labels_to_draw.append((bbox, f"Unknown #{tid}", (100, 100, 100)))

        # 2. 얼굴 정보는 없지만 낙상 정보는 있는 경우 (live_tracks에 없으면 스킵)
        for tid, fs in fall_s.items():
            if tid not in rendered_tids and tid in live_tracks:
                rendered_tids.add(tid)
                labels_to_draw.append((live_tracks[tid], f"Tracking #{tid}", (100, 100, 100)))

        if labels_to_draw:
            pil_img = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))
            draw = ImageDraw.Draw(pil_img)
            font = _get_font(18)
            
            for bbox, text, bg_color in labels_to_draw:
                x1, y1 = bbox[0], bbox[1]
                label_y = max(y1 - 28, 2)
                
                # 배경 사각형
                txt_bbox = draw.textbbox((x1 + 2, label_y), text, font=font)
                pad = 2
                draw.rectangle(
                    (txt_bbox[0] - pad, txt_bbox[1] - pad, txt_bbox[2] + pad, txt_bbox[3] + pad),
                    fill=bg_color
                )
                # 텍스트
                draw.text((x1 + 2, label_y), text, font=font, fill=(255, 255, 255))
            
            out = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

        _, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 85])
        pipeline.push_frame(buf.tobytes())
