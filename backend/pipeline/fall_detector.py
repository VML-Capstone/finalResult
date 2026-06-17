from __future__ import annotations

from collections import defaultdict, deque

import numpy as np

from .config import (ASPECT_RATIO_MIN, FALL_THRESHOLD, HEAD_HIP_RATIO,
                     MIN_FALL_FRAMES, SHOULDER_TILT_MAX, SMOOTHING_WINDOW,
                     WINDOW_SIZE)
from .models import FallPersonState


class FallDetector:
    """track_id 별 독립 버퍼로 낙상 점수를 계산한다."""

    def __init__(self, lpn_model, tcn_model) -> None:
        self._lpn    = lpn_model
        self._tcn    = tcn_model
        self._kpts     = defaultdict(lambda: deque(maxlen=WINDOW_SIZE))
        self._scores   = defaultdict(lambda: deque(maxlen=SMOOTHING_WINDOW))
        self._maxd     = defaultdict(lambda: deque(maxlen=150))
        self._fall_cnt = defaultdict(int)
        self._last_seen = {}
        self._current_frame = 0
        self._grace_period = 150 # 5초 (30fps)

    def update(self, track_id: int, kpts_17: np.ndarray,
               bbox: tuple) -> FallPersonState:
        self._current_frame += 1
        self._last_seen[track_id] = self._current_frame
        
        kpts_13 = None
        if kpts_17 is not None and len(kpts_17) >= 13:
            hip_center = (kpts_17[11] + kpts_17[12]) / 2.0
            kpts_13    = np.vstack((hip_center, kpts_17[5:17]))
            self._kpts[track_id].append(kpts_13)
        else:
            buf = self._kpts[track_id]
            if buf:
                self._kpts[track_id].append(buf[-1])

        score  = 0.0
        status = "WAIT"
        if len(self._kpts[track_id]) == WINDOW_SIZE:
            inp   = self._preprocess(track_id)
            ln_o  = self._lpn(inp, training=False)
            raw   = float(self._tcn(ln_o, training=False).numpy().flatten()[0])
            self._scores[track_id].append(raw)
            score = sum(self._scores[track_id]) / len(self._scores[track_id])
            geo_ok = self._geo_check(kpts_17, bbox)
            if score > FALL_THRESHOLD and geo_ok:
                self._fall_cnt[track_id] += 1
            else:
                self._fall_cnt[track_id] = max(0, self._fall_cnt[track_id] - 1)
            status = "FALL!!" if self._fall_cnt[track_id] >= MIN_FALL_FRAMES else "NORMAL"

        return FallPersonState(track_id=track_id, status=status,
                               score=score, bbox=bbox, kpts_13=kpts_13)

    def handover(self, old_tid: int, new_tid: int):
        """기존 track의 히스토리를 새로운 track으로 이관한다 (ID flip 대응)."""
        if old_tid not in self._kpts:
            return
        self._kpts[new_tid]     = self._kpts[old_tid].copy()
        self._scores[new_tid]   = self._scores[old_tid].copy()
        self._maxd[new_tid]     = self._maxd[old_tid].copy()
        self._fall_cnt[new_tid] = self._fall_cnt[old_tid]
        self._last_seen[new_tid] = self._current_frame
        print(f"[FallDetector] Handover: {old_tid} -> {new_tid}")

    def cleanup(self, active_ids: set) -> None:
        self._current_frame += 1
        for tid in active_ids:
            self._last_seen[tid] = self._current_frame

        stale = [
            tid for tid in list(self._kpts.keys())
            if tid not in active_ids and (self._current_frame - self._last_seen.get(tid, 0)) > self._grace_period
        ]
        for tid in stale:
            self._kpts.pop(tid, None)
            self._scores.pop(tid, None)
            self._maxd.pop(tid, None)
            self._fall_cnt.pop(tid, None)
            self._last_seen.pop(tid, None)

    def _geo_check(self, kpts_17: np.ndarray | None, bbox: tuple) -> bool:
        """기하학적 조건으로 낙상 후보 검증. 오탐지 방지용."""
        if kpts_17 is None or len(kpts_17) < 13:
            return True  # 키포인트 없으면 점수만으로 판정

        x1, y1, x2, y2 = bbox
        h = y2 - y1 + 1e-6
        w = x2 - x1 + 1e-6

        # 바운딩 박스 종횡비: 서있는 상태는 세로가 길어 비율이 낮음
        if (w / h) < ASPECT_RATIO_MIN:
            return False

        # 머리-엉덩이 수직 관계: 머리가 엉덩이보다 충분히 위에 있으면 낙상 아님
        head_y = kpts_17[0][1]
        hip_y  = (kpts_17[11][1] + kpts_17[12][1]) / 2.0
        if hip_y > 0 and head_y < hip_y * HEAD_HIP_RATIO:
            return False

        # 어깨 기울기: 특정 카메라 각도에서 어깨가 기울어진 경우 오탐지 방지
        # 어깨가 크게 기울었는데 bbox가 세로로 긴 경우는 오탐지
        if len(kpts_17) >= 7:
            tilt = abs(float(kpts_17[5][1]) - float(kpts_17[6][1])) / h
            if tilt > SHOULDER_TILT_MAX and (w / h) < 1.0:
                return False

        return True

    def _preprocess(self, tid: int) -> np.ndarray:
        arr  = np.array(self._kpts[tid])   # (W, 13, 2)
        root = arr[:, 0:1, :]
        cent = arr - root
        cent[:, :, 1] = -cent[:, :, 1]
        cur_max = np.max(np.abs(cent))
        self._maxd[tid].append(cur_max)
        safe = np.max(self._maxd[tid]) + 1e-6
        return (cent / safe).reshape(1, WINDOW_SIZE, 26).astype(np.float32)
