# db_utils.py
"""
DB 포맷: [4B N][4B D] + N개의 [D × 4B float32]
labels.txt: 줄바꿈 구분 이름 목록

D 는 헤더에서 읽으므로 128(MobileFaceNet) / 512(AdaFace) 모두 지원.
"""
import struct
from pathlib import Path

import numpy as np

_FALLBACK_DIM = 128   # 빈 DB 생성 시 기본값 (실제 저장 시 emb 차원 사용)


def load_db(bin_path: str, lbl_path: str) -> tuple[np.ndarray, list[str]]:
    """DB 파일에서 embedding 행렬과 label 목록을 로드한다."""
    bin_p = Path(bin_path)
    lbl_p = Path(lbl_path)

    if not bin_p.exists() or not lbl_p.exists():
        return np.empty((0, _FALLBACK_DIM), dtype=np.float32), []

    with open(bin_p, "rb") as f:
        n, d = struct.unpack("<II", f.read(8))
        embs = np.frombuffer(f.read(n * d * 4), dtype=np.float32).reshape(n, d).copy()

    labels = [ln for ln in lbl_p.read_text(encoding="utf-8").splitlines() if ln]

    if len(labels) != n:
        raise ValueError(f"DB 불일치: emb={n}, label={len(labels)}")

    return embs, labels


def save_db(embs: np.ndarray, labels: list[str],
            bin_path: str, lbl_path: str) -> None:
    """embedding 행렬과 label을 DB 파일로 저장한다. 차원은 embs에서 자동 결정."""
    n, d = (0, _FALLBACK_DIM) if len(labels) == 0 else embs.shape
    assert len(labels) == n, f"shape 불일치: emb rows={n}, labels={len(labels)}"

    with open(bin_path, "wb") as f:
        f.write(struct.pack("<II", n, d))
        if n > 0:
            f.write(embs.astype(np.float32).tobytes())

    Path(lbl_path).write_text(
        "\n".join(labels) + ("\n" if labels else ""), encoding="utf-8"
    )


def append_to_db(name: str, emb: np.ndarray,
                 bin_path: str, lbl_path: str) -> None:
    """name 의 embedding 을 DB에 추가하거나 기존 항목을 덮어쓴다."""
    embs, labels = load_db(bin_path, lbl_path)
    emb = emb.flatten().astype(np.float32)
    d   = len(emb)

    # 차원이 다른 기존 DB → 초기화 (모델 교체 시)
    if embs.size > 0 and embs.shape[1] != d:
        print(f"[db_utils] DB 차원 변경 ({embs.shape[1]} → {d}): 기존 데이터를 초기화합니다.")
        embs   = np.empty((0, d), dtype=np.float32)
        labels = []

    emb = emb.reshape(1, d)
    if name in labels:
        idx = labels.index(name)
        embs[idx] = emb
    else:
        embs   = np.vstack([embs, emb]) if embs.size > 0 else emb
        labels.append(name)

    save_db(embs, labels, bin_path, lbl_path)


def remove_from_db(name: str, bin_path: str, lbl_path: str) -> None:
    """name 을 DB에서 삭제한다."""
    embs, labels = load_db(bin_path, lbl_path)
    if name not in labels:
        raise KeyError(f"'{name}' not found in DB")
    idx    = labels.index(name)
    embs   = np.delete(embs, idx, axis=0)
    labels.pop(idx)
    save_db(embs, labels, bin_path, lbl_path)
