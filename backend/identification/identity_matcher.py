"""Module 7: Identity Matcher — FAISS IndexFlatIP로 코사인 유사도 기반 신원 검색.

face_db/db.bin + labels.txt 를 읽어 인덱스를 구축하고,
파일 변경 감지 시 자동으로 핫 리로드한다.
"""
from __future__ import annotations

import os
import struct
import threading
import time
from dataclasses import dataclass

import faiss
import numpy as np

from . import config


@dataclass
class MatchResult:
    person_id: str
    similarity: float   # 코사인 유사도 [0, 1]
    rank: int


class IdentityMatcher:
    """FAISS 기반 얼굴 임베딩 매처.

    L2 정규화 벡터의 내적 = 코사인 유사도이므로 IndexFlatIP 사용.

    Args:
        embedder: FaceEmbedder 인스턴스. 전달 시 embedding_dim 과 similarity_thresh 를
                  embedder 값으로 자동 설정한다 (AdaFace ↔ MobileFaceNet 자동 전환).
    """

    def __init__(
        self,
        db_bin: str    = config.DB_BIN,
        db_labels: str = config.DB_LABELS,
        dim: int       = config.EMBEDDING_DIM,
        threshold: float = config.ADAFACE_SIMILARITY_THRESH,
        embedder=None,
    ):
        self._db_bin    = db_bin
        self._db_labels = db_labels

        # embedder 가 주어지면 그 값을 우선 사용 (AdaFace↔MobileFaceNet 자동 전환)
        if embedder is not None:
            self._dim       = embedder.embedding_dim
            self._threshold = embedder.similarity_thresh
            print(f"[IdentityMatcher] 임베딩 차원={self._dim}, 유사도 임계={self._threshold} "
                  f"({embedder.model_name})")
        else:
            self._dim       = dim
            self._threshold = threshold

        self._index: faiss.IndexFlatIP | None = None
        self._labels: list[str] = []
        self._lock   = threading.RLock()

        self._last_mtime: float = 0.0
        self._load()

        # 백그라운드 파일 감시 스레드
        watcher = threading.Thread(target=self._watch_db, daemon=True)
        watcher.start()

    # ── 공개 API ──────────────────────────────────────────────────────────────

    def search(
        self, embedding: np.ndarray, top_k: int = 5
    ) -> list[MatchResult]:
        """임베딩을 받아 유사도 순 MatchResult 목록을 반환한다.

        threshold 미달 결과는 제외된다.
        """
        with self._lock:
            if self._index is None or self._index.ntotal == 0:
                return []
            query = embedding.reshape(1, -1).astype(np.float32)
            k     = min(top_k, self._index.ntotal)
            sims, ids = self._index.search(query, k)

        results: list[MatchResult] = []
        for rank, (sim, idx) in enumerate(zip(sims[0], ids[0])):
            if idx < 0 or float(sim) < self._threshold:
                continue
            results.append(MatchResult(
                person_id=self._labels[idx],
                similarity=float(sim),
                rank=rank + 1,
            ))
        return results

    def best_match(self, embedding: np.ndarray) -> MatchResult | None:
        """가장 유사한 후보 하나만 반환 (threshold 미달이면 None)."""
        results = self.search(embedding, top_k=1)
        return results[0] if results else None

    def reload(self) -> None:
        """DB 파일로부터 인덱스를 즉시 다시 로드한다."""
        self._load()

    @property
    def similarity_thresh(self) -> float:
        return self._threshold

    @property
    def num_registered(self) -> int:
        with self._lock:
            return len(self._labels)

    @property
    def registered_names(self) -> list[str]:
        with self._lock:
            return list(self._labels)

    # ── 내부 메서드 ───────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            embs, labels = self._read_db()
        except Exception as e:
            print(f"[IdentityMatcher] DB 로드 실패: {e}")
            return

        index = faiss.IndexFlatIP(self._dim)
        if len(embs) > 0:
            index.add(embs)

        with self._lock:
            self._index  = index
            self._labels = labels
            try:
                self._last_mtime = os.path.getmtime(self._db_bin)
            except OSError:
                self._last_mtime = 0.0

        print(f"[IdentityMatcher] {len(labels)}명 로드 완료: {labels}")

    def _read_db(self) -> tuple[np.ndarray, list[str]]:
        if not os.path.exists(self._db_bin) or not os.path.exists(self._db_labels):
            return np.empty((0, self._dim), np.float32), []

        with open(self._db_bin, "rb") as f:
            n, d = struct.unpack("<II", f.read(8))
            if d != self._dim:
                raise ValueError(f"DB 차원 불일치: 기대={self._dim}, 실제={d}")
            raw  = f.read(n * d * 4)
            embs = np.frombuffer(raw, np.float32).reshape(n, d).copy()

        with open(self._db_labels, encoding="utf-8") as f:
            labels = [line.strip() for line in f if line.strip()]

        if len(labels) != n:
            raise ValueError(f"DB 불일치: emb={n}, label={len(labels)}")

        return embs, labels

    def _watch_db(self) -> None:
        """db.bin 변경을 2초마다 감지해 자동 리로드한다."""
        while True:
            time.sleep(2.0)
            try:
                mtime = os.path.getmtime(self._db_bin)
                if mtime > self._last_mtime:
                    print("[IdentityMatcher] DB 변경 감지 → 리로드")
                    self._load()
            except OSError:
                pass
