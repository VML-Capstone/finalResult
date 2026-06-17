from __future__ import annotations

import threading
import time
from collections import deque

from .models import FacePersonState, FallPersonState


class PipelineState:
    """스레드 간 낙상·얼굴 상태와 MJPEG 프레임을 공유."""

    def __init__(self) -> None:
        self._fall_lock    = threading.RLock()
        self._face_lock    = threading.RLock()
        self._frame_lock   = threading.RLock()
        self._skel_lock    = threading.RLock()
        self._buf_lock     = threading.RLock()
        self._patient_lock = threading.RLock()
        self._handover_lock = threading.Lock()
        self._live_lock    = threading.RLock()

        self._fall: dict[int, FallPersonState] = {}
        self._face: dict[int, FacePersonState] = {}
        self._live_tracks: dict[int, tuple] = {}  # tid → (x1,y1,x2,y2) — YOLO 실시간 위치
        self._frame: bytes | None = None
        self._frame_event = threading.Event()  # 새 프레임 도착 신호
        self._skeleton_on: bool = True
        self._patient_cache: dict[str, dict] = {}
        # (timestamp, jpeg_bytes) 링 버퍼 — 약 20초 분량
        self._frame_buf: deque = deque(maxlen=600)
        
        # ID Flip 대응: old_tid -> new_tid 매핑 (일시 보관)
        self._handover_map: dict[int, int] = {}

    def register_handover(self, old_tid: int, new_tid: int):
        with self._handover_lock:
            self._handover_map[old_tid] = new_tid

    def pop_handover(self, old_tid: int) -> int | None:
        with self._handover_lock:
            return self._handover_map.pop(old_tid, None)

    def find_new_id(self, old_tid: int) -> int | None:
        """old_tid에 대응하는 최신 new_tid가 있는지 확인 (여러 번 flip된 경우 대비)."""
        with self._handover_lock:
            curr = old_tid
            visited = {curr}
            while curr in self._handover_map:
                curr = self._handover_map[curr]
                if curr in visited: break # 순환 방지
                visited.add(curr)
            return curr if curr != old_tid else None

    def load_patients(self, supabase_client) -> None:
        """Supabase 환자 목록을 로드하여 로컬 캐시를 갱신한다."""
        if supabase_client is None:
            return
        try:
            res = (supabase_client.table("patients")
                   .select("*, doctors(name)")
                   .neq("status", "삭제됨")
                   .execute())
            cache: dict[str, dict] = {}
            for p in (res.data or []):
                entry = {
                    **p,
                    "doctor": (p.get("doctors") or {}).get("name", "담당의사"),
                }
                # face_db_name 우선, 없으면 name으로 인덱싱 (소문자 정규화)
                for field in ("face_db_name", "name"):
                    key = (p.get(field) or "").strip().lower()
                    if key and key not in cache:
                        cache[key] = entry
            with self._patient_lock:
                self._patient_cache = cache
            print(f"[PatientCache] {len(cache)}명 갱신 완료")
        except Exception as e:
            print(f"[PatientCache] 갱신 실패: {e}")

    def _resolve_patient(self, person_id: str | None) -> dict | None:
        if not person_id or person_id.strip().lower() == "unknown":
            return None
        with self._patient_lock:
            return self._patient_cache.get(person_id.strip().lower())

    def set_live_tracks(self, tid_boxes: dict[int, tuple]) -> None:
        with self._live_lock:
            self._live_tracks = tid_boxes

    def get_live_tracks(self) -> dict[int, tuple]:
        with self._live_lock:
            return dict(self._live_tracks)

    def skeleton_enabled(self) -> bool:
        with self._skel_lock:
            return self._skeleton_on

    def toggle_skeleton(self) -> bool:
        with self._skel_lock:
            self._skeleton_on = not self._skeleton_on
            return self._skeleton_on

    def set_fall(self, states: dict) -> None:
        with self._fall_lock:
            self._fall = states

    def get_fall(self) -> dict:
        with self._fall_lock:
            return dict(self._fall)

    def set_face(self, states: dict) -> None:
        with self._face_lock:
            self._face = states

    def get_face(self) -> dict:
        with self._face_lock:
            return dict(self._face)

    def push_frame(self, jpeg: bytes) -> None:
        with self._frame_lock:
            self._frame = jpeg
        self._frame_event.set()
        self._frame_event.clear()

    def get_frame(self, timeout: float | None = None) -> bytes | None:
        """새 프레임이 올 때까지 대기하거나 즉시 반환."""
        if timeout is not None:
            self._frame_event.wait(timeout)
        with self._frame_lock:
            return self._frame

    def push_raw_frame(self, jpeg: bytes) -> None:
        with self._buf_lock:
            self._frame_buf.append((time.time(), jpeg))

    def snapshot_buffer(self) -> list:
        with self._buf_lock:
            return list(self._frame_buf)

    def get_status(self) -> dict:
        merged: dict[int, dict] = {}
        for tid, fs in self.get_fall().items():
            merged[tid] = {
                "track_id":    tid,
                "fall_status": fs.status,
                "fall_score":  round(fs.score, 3),
                "bbox":        list(fs.bbox),
            }
        for tid, fc in self.get_face().items():
            if tid not in merged:
                merged[tid] = {"track_id": tid, "bbox": list(fc.bbox)}
            merged[tid].update({
                "person_id":   fc.person_id,
                "confidence":  round(fc.confidence, 3),
                "similarity":  round(fc.similarity, 3),
                "patient_info": self._resolve_patient(fc.person_id),
            })
        return {"timestamp": time.time(), "tracks": list(merged.values())}
