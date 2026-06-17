"""Module 4: Image Enhancer

개선 파이프라인 (고령자 CCTV 특화):
  1. Bilateral Filter    — 주름 텍스처 보존하면서 노이즈 감소
  2. MSRCR              — 다중 스케일 Retinex 조명 정규화 (저조도·역광 대응)
  3. CLAHE              — 지역 대비 향상 (LAB L 채널 적용)
  4. Adaptive Sharpening — Laplacian 기반 적응 선명도 향상
  5. ArcFace 정렬       — 5점 랜드마크 Affine warp → 112×112

선택 옵션:
  • CodeFormer          — models/codeformer.pth 가 존재하면 GAN 복원 단계 삽입
                         (basicsr + facexlib 설치 필요)
"""
from __future__ import annotations

import os

import cv2
import numpy as np

from . import config

_MSRCR_SKIP_LAP = 80.0  # Laplacian 분산이 이 이상이면 이미지가 충분히 선명 → MSRCR 생략

# ── MSRCR 조명 정규화 ──────────────────────────────────────────────────────────

def _msrcr(
    img: np.ndarray,
    sigmas: tuple = (15, 80, 250),
) -> np.ndarray:
    """Multi-Scale Retinex with Color Restoration.

    조명 불균일·역광·어두운 CCTV 환경에서 얼굴 대비를 균일화한다.
    각 채널 독립 처리 → 색상 왜곡 최소화.
    """
    img_f   = img.astype(np.float64) + 1.0
    log_img = np.log(img_f)

    msr = np.zeros_like(log_img)
    for s in sigmas:
        blurred = cv2.GaussianBlur(img_f, (0, 0), s)
        msr += log_img - np.log(blurred + 1.0)
    msr /= len(sigmas)

    # 색상 복원 가중치: 각 채널 비율로 보정
    total   = img_f.sum(axis=2, keepdims=True).clip(min=1.0)
    cr      = np.log((img_f / total * 255.0).clip(min=1.0))
    result  = msr * cr * 125.0 + 128.0

    result -= result.min()
    rng     = result.max()
    if rng < 1e-3:   # 균일 이미지 (완전 어두움 등) — 원본 반환
        return img
    result  = result / rng * 255.0
    return result.clip(0, 255).astype(np.uint8)


# ── 적응형 선명도 향상 ─────────────────────────────────────────────────────────

def _adaptive_sharpen(img: np.ndarray, strength: float = 0.5) -> np.ndarray:
    """Laplacian 기반 언샤프 마스킹.

    흐릿한 영역(낮은 Laplacian)에만 강하게 적용해 과도한 선명화 방지.
    """
    gray    = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    # 이미 선명하면 약하게, 흐리면 강하게
    k       = strength * max(0.2, 1.0 - lap_var / 500.0)

    blurred  = cv2.GaussianBlur(img, (5, 5), 1.0)
    sharpened = cv2.addWeighted(img, 1.0 + k, blurred, -k, 0)
    return sharpened.clip(0, 255).astype(np.uint8)


# ── CodeFormer 선택적 통합 ────────────────────────────────────────────────────

class _CodeFormerRestorer:
    """CodeFormer 경량 복원 모델 래퍼.

    models/codeformer.pth 와 basicsr + facexlib 가 설치되어 있을 때만 활성화.
    """

    def __init__(self, ckpt: str, device: str = "cuda"):
        from basicsr.archs.codeformer_arch import CodeFormer  # type: ignore
        import torch

        self._dev = torch.device(device if torch.cuda.is_available() else "cpu")
        self._model = CodeFormer(
            dim_embd=512, codebook_size=1024, n_head=8, n_layers=9,
            connect_list=["32", "64", "128", "256"],
        ).to(self._dev)
        ckpt_data = torch.load(ckpt, map_location="cpu")
        weights   = ckpt_data.get("params_ema", ckpt_data.get("params", ckpt_data))
        self._model.load_state_dict(weights)
        self._model.eval()
        print("[ImageEnhancer] CodeFormer 로드 완료")

    def restore(self, img_bgr: np.ndarray, fidelity: float = 0.7) -> np.ndarray:
        import torch
        import torchvision.transforms as T

        tf = T.Compose([T.ToTensor(), T.Normalize([0.5] * 3, [0.5] * 3)])
        inp = tf(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)).unsqueeze(0).to(self._dev)

        with torch.no_grad():
            out = self._model(inp, w=fidelity, adain=True)[0]

        out = out.squeeze(0).cpu().clamp(-1, 1).permute(1, 2, 0).numpy()
        out = ((out + 1) / 2 * 255).astype(np.uint8)
        return cv2.cvtColor(out, cv2.COLOR_RGB2BGR)


# ── 메인 클래스 ───────────────────────────────────────────────────────────────

class ImageEnhancer:
    """얼굴 영역을 112×112 ArcFace 표준으로 정렬하고 고령자 CCTV 특화 향상 파이프라인을 적용한다.

    Args:
        use_codeformer: True 이면 codeformer.pth 로드 시도 (없으면 MSRCR 파이프라인 사용)
        use_msrcr:      False 이면 CLAHE 만 사용 (속도 우선)
    """

    def __init__(
        self,
        dst_pts: np.ndarray = config.ARCFACE_DST,
        clahe_clip: float   = config.CLAHE_CLIP,
        clahe_tile: tuple   = config.CLAHE_TILE,
        use_codeformer: bool = True,
        use_msrcr: bool      = True,
    ):
        self._dst       = dst_pts
        self._clahe     = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=clahe_tile)
        self._use_msrcr = use_msrcr
        self._cf: _CodeFormerRestorer | None = None

        if use_codeformer and os.path.exists(config.CODEFORMER_CKPT):
            try:
                self._cf = _CodeFormerRestorer(config.CODEFORMER_CKPT)
            except Exception as e:
                print(f"[ImageEnhancer] CodeFormer 로드 실패 (MSRCR 사용): {e}")

    # ── 공개 API ──────────────────────────────────────────────────────────────

    def align_and_enhance(
        self,
        frame: np.ndarray,
        lm5: np.ndarray,
    ) -> np.ndarray | None:
        """5점 랜드마크로 Affine 정렬 후 고령자 특화 향상 파이프라인 적용.

        반환: 112×112 BGR, 실패 시 None
        """
        M, _ = cv2.estimateAffinePartial2D(lm5, self._dst)
        if M is None:
            return None

        aligned = cv2.warpAffine(
            frame, M, (112, 112),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT,
        )

        return self._enhance(aligned)

    @staticmethod
    def laplacian_score(img_bgr: np.ndarray) -> float:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())

    # ── 내부 파이프라인 ───────────────────────────────────────────────────────

    def _enhance(self, img: np.ndarray) -> np.ndarray:
        # 1) CodeFormer (가용 시): 저화질 복원을 먼저 수행
        if self._cf is not None:
            try:
                img = self._cf.restore(img, fidelity=0.7)
            except Exception:
                pass

        # 2) Bilateral Filter — 주름 텍스처를 뭉개지 않고 노이즈만 감소
        img = cv2.bilateralFilter(img, d=5, sigmaColor=40, sigmaSpace=40)

        # 3) MSRCR — 조명 정규화 (역광·어두움). 이미 선명한 얼굴은 생략해 ~50ms 절감.
        if self._use_msrcr:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            if float(cv2.Laplacian(gray, cv2.CV_64F).var()) < _MSRCR_SKIP_LAP:
                img = _msrcr(img)

        # 4) CLAHE — 지역 대비 향상 (LAB L 채널)
        img = self._apply_clahe(img)

        # 5) Adaptive Sharpening — 흐린 얼굴에만 선명화 적용
        img = _adaptive_sharpen(img, strength=0.4)

        return img

    def _apply_clahe(self, img: np.ndarray) -> np.ndarray:
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        l_eq = self._clahe.apply(l)
        return cv2.cvtColor(cv2.merge([l_eq, a, b]), cv2.COLOR_LAB2BGR)
