"""Module 6: Face Embedder

AdaFace IR-50 (PyTorch, 512-dim) 우선 로드.
models/adaface_ir50_ms1mv2.ckpt 없으면 MobileFaceNet (NCNN, 128-dim) 으로 폴백.

AdaFace 장점 (vs MobileFaceNet):
  • 512-dim 임베딩 → 동양인 고밀집 임베딩 공간 분리 개선
  • Adaptive Margin Loss: 화질이 낮을수록 margin 을 유동적으로 조정 → CCTV 환경 강인
  • MS1MV2 (약 590만 장) 학습 → 다양한 조명·각도 대응

AdaFace 체크포인트 다운로드:
  python download_adaface.py
"""
from __future__ import annotations

import os
from typing import Literal

import cv2
import numpy as np
import torch
import torch.nn as nn
from torch.nn import (BatchNorm1d, BatchNorm2d, Conv2d,
                      Dropout, Flatten, Linear, Module, PReLU, Sequential)

from . import config


# ══════════════════════════════════════════════════════════════════════════════
# AdaFace IResNet Backbone
# ══════════════════════════════════════════════════════════════════════════════

class _IResBlock(Module):
    """Improved Residual Block (AdaFace / ArcFace 공통 빌딩 블록)."""

    def __init__(self, in_c: int, out_c: int, stride: int):
        super().__init__()
        # shortcut: 차원이 같으면 MaxPool(=stride 적용), 다르면 1×1 Conv
        if in_c == out_c:
            self.shortcut_layer = nn.MaxPool2d(1, stride)
        else:
            self.shortcut_layer = Sequential(
                Conv2d(in_c, out_c, 1, stride, bias=False),
                BatchNorm2d(out_c))

        self.res_layer = Sequential(
            BatchNorm2d(in_c),
            Conv2d(in_c, out_c, 3, 1, 1, bias=False),
            BatchNorm2d(out_c),
            PReLU(out_c),
            Conv2d(out_c, out_c, 3, stride, 1, bias=False),
            BatchNorm2d(out_c))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.res_layer(x) + self.shortcut_layer(x)


# IR-18/50/100 stage 구성: (출력 채널, 블록 수)
_STAGE_CFG: dict[int, list[tuple[int, int]]] = {
    18:  [(64, 2), (128, 2), (256, 2), (512, 2)],
    50:  [(64, 3), (128, 4), (256, 14), (512, 3)],
    100: [(64, 3), (128, 13), (256, 30), (512, 3)],
}
_STAGE_IN = [64, 64, 128, 256]   # 각 stage 첫 블록의 입력 채널


class _IResNet(Module):
    """AdaFace / ArcFace IResNet Backbone.

    입력:  (B, 3, 112, 112) float32, 픽셀 범위 [0, 1] 또는 [-1, 1]
    출력:  (B, 512) L2 정규화 임베딩
    """

    def __init__(self, num_layers: int = 50, dropout: float = 0.4):
        super().__init__()
        assert num_layers in _STAGE_CFG, f"num_layers 는 {list(_STAGE_CFG)} 중 하나"

        self.input_layer = Sequential(
            Conv2d(3, 64, 3, 1, 1, bias=False),
            BatchNorm2d(64),
            PReLU(64))

        modules: list[Module] = []
        for i, (out_c, n) in enumerate(_STAGE_CFG[num_layers]):
            # 각 stage 첫 블록: stride=2 (112→56→28→14→7)
            modules.append(_IResBlock(_STAGE_IN[i], out_c, 2))
            for _ in range(n - 1):
                modules.append(_IResBlock(out_c, out_c, 1))
        self.body = Sequential(*modules)

        # 112×112 입력 → 7×7 feature map (stride=2 × 4번)
        self.output_layer = Sequential(
            BatchNorm2d(512),
            Dropout(p=dropout),
            Flatten(),
            Linear(512 * 7 * 7, 512),
            BatchNorm1d(512, affine=False))

        # 추론 전용 모델: eval 모드로 고정 (BatchNorm1d 배치=1 오류 방지)
        self.eval()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.input_layer(x)
        x = self.body(x)
        x = self.output_layer(x)
        return nn.functional.normalize(x, dim=1)


def _load_adaface(ckpt_path: str, num_layers: int, device: torch.device) -> _IResNet:
    """AdaFace 체크포인트를 로드해 eval 모드 모델을 반환한다."""
    model = _IResNet(num_layers).to(device)

    raw = torch.load(ckpt_path, map_location="cpu", weights_only=False)

    # 체크포인트 포맷 정규화 (state_dict / model / backbone 래퍼 벗기기)
    state: dict = raw
    for key in ("state_dict", "model_state_dict", "backbone"):
        if key in raw and isinstance(raw[key], dict):
            state = raw[key]
            break

    # AdaFace 공식 체크포인트: 'model.*' (backbone) + 'head.*' (loss head) 혼재
    # → backbone 키만 추출하여 접두사 제거
    _STRIP = ("model.", "backbone.", "module.")
    _SKIP  = ("head.", "fc.", "logits.", "margin_softmax.", "am_softmax.")

    backbone: dict = {}
    for k, v in state.items():
        if k.startswith(_SKIP):
            continue
        stripped = k
        for pfx in _STRIP:
            if k.startswith(pfx):
                stripped = k[len(pfx):]
                break
        backbone[stripped] = v

    model.load_state_dict(backbone, strict=True)
    model.eval()
    return model


# ══════════════════════════════════════════════════════════════════════════════
# MobileFaceNet 폴백 (기존 NCNN 모델)
# ══════════════════════════════════════════════════════════════════════════════

class _MFaceNetEmbedder:
    def __init__(self):
        import ncnn
        self._net = ncnn.Net()
        self._net.opt.use_vulkan_compute = False
        self._net.opt.num_threads = 2
        self._net.load_param(config.MFACENET_PARAM)
        self._net.load_model(config.MFACENET_BIN)

    def embed(self, aligned_bgr: np.ndarray) -> np.ndarray | None:
        import ncnn
        mat = ncnn.Mat.from_pixels(aligned_bgr, ncnn.Mat.PixelType.PIXEL_BGR2RGB, 112, 112)
        ex  = self._net.create_extractor()
        ex.input("data", mat)
        _, out = ex.extract("fc1")
        emb = np.array(out).flatten().astype(np.float32)
        n   = np.linalg.norm(emb)
        return emb / n if n > 1e-8 else None


# ══════════════════════════════════════════════════════════════════════════════
# 공개 임베더 클래스
# ══════════════════════════════════════════════════════════════════════════════

class FaceEmbedder:
    """AdaFace IR-50 우선, 폴백 시 MobileFaceNet 사용.

    Properties:
        embedding_dim:     현재 활성 모델의 임베딩 차원 (512 또는 128)
        model_name:        "adaface_ir50" 또는 "mobilefacenet"
        similarity_thresh: 권장 코사인 유사도 임계값
    """

    def __init__(
        self,
        ckpt_path: str   = config.ADAFACE_CKPT,
        num_layers: int  = config.ADAFACE_LAYERS,
        min_sharpness: float = config.MIN_LAPLACIAN,
        device: str | None = None,
    ):
        self._min_sharpness = min_sharpness
        self._adaface: _IResNet | None  = None
        self._mfnet:  _MFaceNetEmbedder | None = None

        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self._device = torch.device(device)

        if os.path.exists(ckpt_path):
            try:
                self._adaface = _load_adaface(ckpt_path, num_layers, self._device)
                print(f"[FaceEmbedder] AdaFace IR-{num_layers} 로드 완료 ({device})")
                return
            except Exception as e:
                print(f"[FaceEmbedder] AdaFace 로드 실패 → MobileFaceNet 폴백: {e}")

        self._mfnet = _MFaceNetEmbedder()
        print("[FaceEmbedder] MobileFaceNet (NCNN) 사용 중. 정확도 향상을 위해 AdaFace 가중치를 다운로드하세요.")
        print("  →  python download_adaface.py")

    # ── 공개 속성 ─────────────────────────────────────────────────────────────

    @property
    def embedding_dim(self) -> int:
        return 512 if self._adaface is not None else 128

    @property
    def model_name(self) -> Literal["adaface_ir50", "mobilefacenet"]:
        return "adaface_ir50" if self._adaface is not None else "mobilefacenet"

    @property
    def similarity_thresh(self) -> float:
        """권장 코사인 유사도 임계값 (모델별 분포 차이 반영)."""
        return config.ADAFACE_SIMILARITY_THRESH if self._adaface is not None else config.MFACENET_SIMILARITY_THRESH

    # ── 임베딩 추출 ───────────────────────────────────────────────────────────

    def embed(self, aligned_bgr: np.ndarray) -> np.ndarray | None:
        """112×112 BGR 정렬 얼굴 → L2 정규화 임베딩 벡터.

        선명도 미달(흐릿한 얼굴) 이면 None 반환.
        """
        from .image_enhancer import ImageEnhancer
        if ImageEnhancer.laplacian_score(aligned_bgr) < self._min_sharpness:
            return None

        if self._adaface is not None:
            return self._embed_adaface(aligned_bgr)
        return self._mfnet.embed(aligned_bgr)  # type: ignore[union-attr]

    # ── 내부 ─────────────────────────────────────────────────────────────────

    def _embed_adaface(self, img_bgr: np.ndarray) -> np.ndarray | None:
        # BGR → RGB, [0,255] → [-1,1] (AdaFace 정규화 관례)
        img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB).astype(np.float32)
        img_rgb = (img_rgb - 127.5) / 128.0  # AdaFace 학습 시 사용한 전처리

        tensor = torch.from_numpy(img_rgb.transpose(2, 0, 1)).unsqueeze(0).to(self._device)

        with torch.no_grad():
            emb = self._adaface(tensor)

        return emb.squeeze(0).cpu().numpy().astype(np.float32)
