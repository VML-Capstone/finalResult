"""Module 8: Identity Manager — Track ID → Person ID 매핑을 슬라이딩 윈도우 투표로 안정화한다."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

from . import config


@dataclass
class PersonIdentity:
    track_id: int
    person_id: str | None     # None = 미확인
    confidence: float = 0.0   # 다수결 비율
    vote_count: int   = 0
    total_votes: int  = 0


class IdentityManager:
    """Track ID마다 슬라이딩 윈도우 내 신원 투표 결과를 집계하여 안정적인 ID를 반환한다.

    Args:
        vote_window: 윈도우 크기 (프레임 수)
        min_ratio:   확정에 필요한 최소 다수결 비율 (0~1)
    """

    def __init__(
        self,
        vote_window: int  = config.VOTE_WINDOW,
        min_ratio: float  = config.VOTE_RATIO,
        grace_period_frames: int = 150, # 5초 (30fps 기준)
    ):
        self._window    = vote_window
        self._min_ratio = min_ratio
        self._grace_period = grace_period_frames
        # track_id → deque of (person_id | None)
        self._votes: dict[int, deque] = defaultdict(lambda: deque(maxlen=self._window))
        # track_id → 마지막 확정 ID
        self._confirmed: dict[int, str | None] = {}
        # track_id → 마지막 활성 프레임 번호
        self._last_seen: dict[int, int] = {}
        self._current_frame = 0

    def vote(self, track_id: int, person_id: str | None) -> PersonIdentity:
        """person_id 를 투표에 추가하고 현재 신원 추정 결과를 반환한다."""
        self._last_seen[track_id] = self._current_frame
        
        q = self._votes[track_id]
        if person_id is not None:
            q.append(person_id)

        return self._compute(track_id)

    def get(self, track_id: int) -> PersonIdentity:
        """투표 추가 없이 현재 추정 결과만 반환한다."""
        return self._compute(track_id)

    def handover(self, old_tid: int, new_tid: int):
        """기존 track의 투표/확정 기록을 새로운 track으로 이관한다 (ID flip 대응)."""
        if old_tid not in self._votes and old_tid not in self._confirmed:
            return
        
        if old_tid in self._votes:
            self._votes[new_tid] = self._votes[old_tid].copy()
        if old_tid in self._confirmed:
            self._confirmed[new_tid] = self._confirmed[old_tid]
        
        self._last_seen[new_tid] = self._current_frame
        print(f"[IdentityManager] Handover: {old_tid} -> {new_tid} ({self._confirmed.get(new_tid)})")

    def resolve_conflicts(self, track_similarities: dict[int, float]) -> set[int]:
        """동일 person_id를 가진 track 중 similarity가 낮은 track의 투표를 초기화한다."""
        pid_to_tracks: dict[str, list[int]] = {}
        for tid in track_similarities:
            pid = self._confirmed.get(tid)
            if pid is None:
                continue
            pid_to_tracks.setdefault(pid, []).append(tid)

        cleared: set[int] = set()
        for pid, tids in pid_to_tracks.items():
            if len(tids) < 2:
                continue
            tids_sorted = sorted(tids,
                                 key=lambda t: track_similarities.get(t, 0.0),
                                 reverse=True)
            for loser in tids_sorted[1:]:
                self._votes[loser].clear()
                self._confirmed.pop(loser, None)
                cleared.add(loser)
        return cleared

    def cleanup(self, active_track_ids: set[int]) -> None:
        """더 이상 활성 상태가 아닌 Track의 상태를 유예 기간(grace period) 후에 제거한다."""
        self._current_frame += 1
        
        # 현재 활성화된 ID 업데이트
        for tid in active_track_ids:
            self._last_seen[tid] = self._current_frame

        # 유예 기간이 지난 ID 식별
        stale = [
            tid for tid in list(self._votes.keys())
            if tid not in active_track_ids and (self._current_frame - self._last_seen.get(tid, 0)) > self._grace_period
        ]
        
        for tid in stale:
            self._votes.pop(tid, None)
            self._confirmed.pop(tid, None)
            self._last_seen.pop(tid, None)

    # ── 내부 ─────────────────────────────────────────────────────────────────

    def _compute(self, track_id: int) -> PersonIdentity:
        q = self._votes[track_id]
        if not q:
            # 투표 기록은 없지만 이전에 확정된 ID가 있으면 유지 (persistence)
            prev = self._confirmed.get(track_id)
            return PersonIdentity(track_id=track_id, person_id=prev)

        counts   = Counter(q)
        top_id, top_n = counts.most_common(1)[0]
        total    = len(q)
        ratio    = top_n / total

        if ratio >= self._min_ratio:
            self._confirmed[track_id] = top_id
            return PersonIdentity(
                track_id   = track_id,
                person_id  = top_id,
                confidence = ratio,
                vote_count = top_n,
                total_votes= total,
            )

        # 아직 다수결 미달 — 이전 확정값 유지
        prev = self._confirmed.get(track_id)
        return PersonIdentity(
            track_id    = track_id,
            person_id   = prev,
            confidence  = ratio,
            vote_count  = top_n,
            total_votes = total,
        )
