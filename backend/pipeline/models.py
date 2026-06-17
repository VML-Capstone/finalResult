from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class YOLOResult:
    frame: np.ndarray
    frame_id: int
    track_ids: list
    boxes_xyxy: np.ndarray    # (N, 4)
    keypoints_xy: np.ndarray  # (N, 17, 2)


@dataclass
class FallPersonState:
    track_id: int
    status: str               # "FALL!!" | "NORMAL" | "WAIT"
    score: float
    bbox: tuple
    kpts_13: np.ndarray | None = None


@dataclass
class FacePersonState:
    track_id: int
    person_id: str | None
    confidence: float
    similarity: float
    bbox: tuple
