from __future__ import annotations

import numpy as np


def pairwise_iou(boxes: np.ndarray) -> np.ndarray:
    """NumPy 브로드캐스트 벡터화 IoU 행렬 (N×N)."""
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = (x2 - x1) * (y2 - y1)
    xi1 = np.maximum(x1[:, None], x1[None, :])
    yi1 = np.maximum(y1[:, None], y1[None, :])
    xi2 = np.minimum(x2[:, None], x2[None, :])
    yi2 = np.minimum(y2[:, None], y2[None, :])
    inter = np.maximum(0.0, xi2 - xi1) * np.maximum(0.0, yi2 - yi1)
    union = areas[:, None] + areas[None, :] - inter
    return np.where(union > 0, inter / union, 0.0).astype(np.float32)


def match_face(frame: np.ndarray, bbox: tuple,
               face_det, enhancer, embedder, matcher,
               other_boxes: list | None = None) -> tuple:
    """(person_id | None, similarity) 반환"""
    from ..identification import config as id_cfg
    try:
        face = face_det.largest(frame, bbox)
        if face is None:
            return None, 0.0

        # 얼굴 중심이 다른 track에 더 가까우면 거부
        if other_boxes:
            face_cx  = (face["x1"] + face["x2"]) / 2.0
            face_cy  = (face["y1"] + face["y2"]) / 2.0
            own_cx   = (bbox[0] + bbox[2]) / 2.0
            own_cy   = (bbox[1] + bbox[3]) / 2.0
            own_dist = (face_cx - own_cx) ** 2 + (face_cy - own_cy) ** 2
            for ob in other_boxes:
                oc_x = (ob[0] + ob[2]) / 2.0
                oc_y = (ob[1] + ob[3]) / 2.0
                if (face_cx - oc_x) ** 2 + (face_cy - oc_y) ** 2 < own_dist:
                    return None, 0.0

        aligned = enhancer.align_and_enhance(frame, face["lm"])
        if aligned is None:
            return None, 0.0
        if enhancer.laplacian_score(aligned) < id_cfg.MIN_LAPLACIAN:
            return None, 0.0
        emb = embedder.embed(aligned)
        if emb is None:
            return None, 0.0
        match = matcher.best_match(emb)
        if match is None:
            return None, 0.0
        return match.person_id, match.similarity
    except Exception as e:
        print(f"[FaceWorker] 매칭 오류: {e}")
        return None, 0.0
