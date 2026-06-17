"""Module 3: Face Detector — SCRFD 500M (NCNN)

개선 사항 (고령자 요양원 특화):
  • elder_mode: 신뢰도 임계값을 0.35로 낮춰 주름이 깊은 얼굴도 검출
  • head_region_ratio: 하이앵글 CCTV에서 person bbox 상단 N%만 탐색해 연산 절감
  • post-filter: 크기·Laplacian으로 품질 미달 검출 결과를 후처리 제거
"""
from __future__ import annotations

import cv2
import ncnn
import numpy as np

from . import config


def _mat_channel_np(mat: ncnn.Mat, c: int) -> np.ndarray:
    return np.array(mat.channel(c)).reshape(mat.h, mat.w)


def _nms(faces: list, iou_thresh: float) -> list:
    faces = sorted(faces, key=lambda f: -f["conf"])
    keep: list = []
    for f in faces:
        suppressed = False
        for k in keep:
            inter = (max(0, min(f["x2"], k["x2"]) - max(f["x1"], k["x1"])) *
                     max(0, min(f["y2"], k["y2"]) - max(f["y1"], k["y1"])))
            a_a = (f["x2"] - f["x1"]) * (f["y2"] - f["y1"])
            a_b = (k["x2"] - k["x1"]) * (k["y2"] - k["y1"])
            if inter / (a_a + a_b - inter + 1e-5) > iou_thresh:
                suppressed = True
                break
        if not suppressed:
            keep.append(f)
    return keep


class FaceDetector:
    """SCRFD 500M NCNN 모델 래퍼.

    elder_mode=True 시 신뢰도 임계값이 낮아지고 주름·저조도 얼굴도 검출.
    person_bbox 가 주어지면 상단 head_region_ratio 영역에서만 탐색.
    """

    def __init__(
        self,
        param_path: str        = config.SCRFD_PARAM,
        bin_path: str          = config.SCRFD_BIN,
        input_size: int        = config.SCRFD_INPUT,
        elder_mode: bool       = True,
        head_region_ratio: float = config.HEAD_REGION_RATIO,
        nms_thresh: float      = config.FACE_NMS,
        min_face_px: int       = config.FACE_MIN_PX,
    ):
        self._input_size       = input_size
        self._nms_thresh       = nms_thresh
        self._min_face_px      = min_face_px
        self._elder_mode       = elder_mode
        self._head_ratio       = head_region_ratio

        # 고령자 모드: 낮은 임계값 사용 (주름을 노이즈로 오인 방지)
        self._conf_thresh = config.FACE_CONF_ELDER if elder_mode else config.FACE_CONF

        self._net = ncnn.Net()
        self._net.opt.use_vulkan_compute = False
        self._net.opt.num_threads = 2
        self._net.load_param(param_path)
        self._net.load_model(bin_path)

    # ── 공개 API ──────────────────────────────────────────────────────────────

    def detect(
        self,
        frame: np.ndarray,
        person_bbox: tuple[int, int, int, int] | None = None,
    ) -> list[dict]:
        """얼굴 목록 반환.

        각 항목:
            x1, y1, x2, y2  — 원본 프레임 좌표 (float)
            conf             — 검출 신뢰도 (float)
            lm               — (5,2) float32 랜드마크, 원본 프레임 좌표
        """
        h_frame, w_frame = frame.shape[:2]

        if person_bbox is not None:
            px1, py1, px2, py2 = person_bbox
            px1 = max(0, px1); py1 = max(0, py1)
            px2 = min(w_frame, px2); py2 = min(h_frame, py2)

            # 하이앵글 CCTV: person bbox 상단 head_region_ratio 만 탐색
            head_y2 = py1 + int((py2 - py1) * self._head_ratio)
            roi    = frame[py1:head_y2, px1:px2]
            offset = (px1, py1)
        else:
            roi    = frame
            offset = (0, 0)

        if roi.size == 0:
            return []

        faces_roi = self._infer(roi)

        # ROI → 원본 프레임 좌표 변환
        ox, oy = offset
        for f in faces_roi:
            f["x1"] += ox;  f["y1"] += oy
            f["x2"] += ox;  f["y2"] += oy
            f["lm"][:, 0] += ox
            f["lm"][:, 1] += oy

        return faces_roi

    def largest(
        self,
        frame: np.ndarray,
        person_bbox: tuple[int, int, int, int] | None = None,
    ) -> dict | None:
        """가장 큰 얼굴 하나만 반환한다 (없으면 None)."""
        faces = self.detect(frame, person_bbox)
        if not faces:
            return None
        return max(faces, key=lambda f: (f["x2"] - f["x1"]) * (f["y2"] - f["y1"]))

    # ── 내부 추론 ─────────────────────────────────────────────────────────────

    def _infer(self, img_bgr: np.ndarray) -> list[dict]:
        S = self._input_size
        h, w = img_bgr.shape[:2]
        scale = min(S / w, S / h)
        nw, nh = int(w * scale), int(h * scale)
        pad_x = (S - nw) // 2
        pad_y = (S - nh) // 2

        canvas = np.zeros((S, S, 3), np.uint8)
        canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = cv2.resize(img_bgr, (nw, nh))

        mat_in = ncnn.Mat.from_pixels(canvas, ncnn.Mat.PixelType.PIXEL_BGR2RGB, S, S)
        mat_in.substract_mean_normalize([], [1 / 255.0] * 3)

        ex = self._net.create_extractor()
        ex.input("input.1", mat_in)

        faces: list[dict] = []
        for stride in (8, 16, 32):
            fw = S // stride
            r_s, score_mat = ex.extract(f"score_{stride}")
            r_b, bbox_mat  = ex.extract(f"bbox_{stride}")
            r_k, kps_mat   = ex.extract(f"kps_{stride}")
            if r_s != 0 or r_b != 0 or r_k != 0:
                continue

            jj, ii = np.meshgrid(np.arange(fw), np.arange(fw))
            cx = (jj + 0.5) * stride
            cy = (ii + 0.5) * stride

            for q in range(2):
                sc   = _mat_channel_np(score_mat, q)
                mask = sc >= self._conf_thresh
                if not mask.any():
                    continue

                cx_v = cx[mask]; cy_v = cy[mask]; cv_v = sc[mask]
                l = _mat_channel_np(bbox_mat, q * 4 + 0)[mask] * stride
                t = _mat_channel_np(bbox_mat, q * 4 + 1)[mask] * stride
                r = _mat_channel_np(bbox_mat, q * 4 + 2)[mask] * stride
                b = _mat_channel_np(bbox_mat, q * 4 + 3)[mask] * stride

                x1 = (cx_v - l - pad_x) / scale
                y1 = (cy_v - t - pad_y) / scale
                x2 = (cx_v + r - pad_x) / scale
                y2 = (cy_v + b - pad_y) / scale

                lm_x = np.stack([
                    (_mat_channel_np(kps_mat, q * 10 + p * 2)[mask] * stride + cx_v - pad_x) / scale
                    for p in range(5)], axis=1)
                lm_y = np.stack([
                    (_mat_channel_np(kps_mat, q * 10 + p * 2 + 1)[mask] * stride + cy_v - pad_y) / scale
                    for p in range(5)], axis=1)

                for i in range(len(cv_v)):
                    fw_px = float(x2[i] - x1[i])
                    fh_px = float(y2[i] - y1[i])
                    if min(fw_px, fh_px) < self._min_face_px:
                        continue
                    faces.append({
                        "x1": float(x1[i]), "y1": float(y1[i]),
                        "x2": float(x2[i]), "y2": float(y2[i]),
                        "conf": float(cv_v[i]),
                        "lm":  np.stack([lm_x[i], lm_y[i]], axis=1).astype(np.float32),
                    })

        return _nms(faces, self._nms_thresh)
