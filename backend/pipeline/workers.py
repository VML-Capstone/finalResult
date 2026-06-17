from __future__ import annotations

import queue
import threading
import time

import cv2
import numpy as np

from .config import BYTETRACK_CFG, CAM_ID, FALL_COOLDOWN_SECS, MAX_EMBED_PER_FRAME
from .database import log_fall
from .face_utils import match_face, pairwise_iou
from .fall_detector import FallDetector
from .models import FacePersonState, YOLOResult
from .state import PipelineState
from .video_storage import start_clip_recording


def run_yolo(yolo_model, pipeline: PipelineState,
             latest_raw: list, raw_lock: threading.RLock,
             latest_frame: list, frame_lock: threading.RLock,
             fall_queue: queue.Queue, face_queue: queue.Queue) -> None:
    frame_id = 0
    while True:
        with raw_lock:
            jpeg = latest_raw[0]
            latest_raw[0] = None  # 중복 처리 방지
        if jpeg is None:
            time.sleep(0.01)
            continue

        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            continue

        # imgsz=640으로 상향하여 원거리 객체 및 추적 안정성 개선
        results = yolo_model.track(
            frame, persist=True, verbose=False,
            conf=0.30, iou=0.5, agnostic_nms=True,
            classes=[0], tracker=BYTETRACK_CFG, imgsz=1280,
        )

        r = results[0]
        if r.boxes is not None and r.boxes.id is not None:
            track_ids  = r.boxes.id.int().cpu().tolist()
            boxes_xyxy = r.boxes.xyxy.cpu().numpy()
            kpts       = (r.keypoints.xy.cpu().numpy()
                          if r.keypoints is not None
                          else np.zeros((len(track_ids), 17, 2)))
        else:
            track_ids  = []
            boxes_xyxy = np.zeros((0, 4))
            kpts       = np.zeros((0, 17, 2))

        result = YOLOResult(
            frame=frame.copy(), frame_id=frame_id,
            track_ids=track_ids, boxes_xyxy=boxes_xyxy, keypoints_xy=kpts,
        )

        with frame_lock:
            latest_frame[0] = (frame.copy(), frame_id)

        # 실시간 bbox 위치를 즉시 state에 반영 (annotator가 fall_s 지연 없이 사용)
        live = {tid: tuple(map(int, box))
                for tid, box in zip(track_ids, boxes_xyxy)}
        pipeline.set_live_tracks(live)

        frame_id += 1

        for q in (fall_queue, face_queue):
            if q.full():
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
            try:
                q.put_nowait(result)
            except queue.Full:
                pass


def _cam_no_from_id() -> int:
    import re
    m = re.search(r"\d+", CAM_ID)
    return int(m.group()) if m else 1


def run_fall(detector: FallDetector, fall_queue: queue.Queue,
             pipeline: PipelineState, supabase) -> None:
    prev_states: dict[int, object] = {}
    cumulative_states: dict[int, object] = {}
    fall_cooldown: dict[int, float] = {}  # track_id → 마지막 낙상 감지 시각
    lost_tracks: dict[int, dict] = {}    # track_id → {bbox, center, time, status} (ID flip 대응용)
    cam_no = _cam_no_from_id()
    
    # ID Flip 대응을 위한 설정
    HANDOVER_DIST_THRESH = 80   # 픽셀 단위
    HANDOVER_TIME_THRESH = 2.0  # 초 단위
    GRACE_PERIOD_SECS = 3.0    # UI 표시 유지 시간

    while True:
        try:
            result: YOLOResult = fall_queue.get(timeout=1.0)
        except queue.Empty:
            continue

        try:
            new_active_states: dict[int, object] = {}
            active = set(result.track_ids)
            now = time.time()

            for tid, kp, box in zip(result.track_ids,
                                     result.keypoints_xy,
                                     result.boxes_xyxy):
                bbox = tuple(map(int, box))
                center = np.array([(bbox[0] + bbox[2])/2, (bbox[1] + bbox[3])/2])

                # [ID Flip 대응] 처음 보는 ID라면 최근에 사라진 ID 중 근처에 있던 것이 있는지 확인
                if tid not in prev_states and tid not in lost_tracks:
                    best_old_tid = None
                    min_dist = HANDOVER_DIST_THRESH
                    for old_tid, info in list(lost_tracks.items()):
                        if now - info['time'] > HANDOVER_TIME_THRESH:
                            lost_tracks.pop(old_tid, None)
                            continue
                        dist = np.linalg.norm(center - info['center'])
                        if dist < min_dist:
                            best_old_tid = old_tid
                            min_dist = dist
                    
                    if best_old_tid:
                        detector.handover(best_old_tid, tid)
                        pipeline.register_handover(best_old_tid, tid)
                        if best_old_tid in fall_cooldown:
                            fall_cooldown[tid] = fall_cooldown[best_old_tid]
                        lost_tracks.pop(best_old_tid, None)

                state = detector.update(tid, kp, bbox)
                new_active_states[tid] = state
                
                cooldown_elapsed = now - fall_cooldown.get(tid, 0.0)
                if (state.status == "FALL!!"
                        and (tid not in prev_states or prev_states[tid].status != "FALL!!")
                        and cooldown_elapsed >= FALL_COOLDOWN_SECS):
                    
                    fall_cooldown[tid] = now
                    face_states = pipeline.get_face()
                    log_fall(supabase, tid, state, face_states)

                    fc = face_states.get(tid)
                    patient_name = fc.person_id if fc else None
                    start_clip_recording(pipeline, now, tid, patient_name, cam_no)

            # 사라진 트랙들을 lost_tracks에 보관 및 UI 유지를 위해 cumulative_states 관리
            for tid in set(prev_states) - active:
                s = prev_states[tid]
                bbox = s.bbox
                center = np.array([(bbox[0] + bbox[2])/2, (bbox[1] + bbox[3])/2])
                lost_tracks[tid] = {'center': center, 'time': now, 'status': s.status}

            # 현재 활성 트랙 + 유예 기간 내의 사라진 트랙 합치기 (UI용)
            cumulative_states = {tid: s for tid, s in new_active_states.items()}
            for tid, info in list(lost_tracks.items()):
                if now - info['time'] <= GRACE_PERIOD_SECS:
                    # 사라진 트랙도 이전 상태를 유지해서 UI에 표시 (움직이지는 않음)
                    if tid in prev_states and tid not in cumulative_states:
                        cumulative_states[tid] = prev_states[tid]
                else:
                    # 유예 기간 만료
                    lost_tracks.pop(tid, None)

            detector.cleanup(active)
            prev_states = new_active_states
            pipeline.set_fall(cumulative_states)
            
        except Exception as e:
            print(f"[run_fall] 루프 처리 중 예외 발생: {e}")
            import traceback
            traceback.print_exc()
            time.sleep(0.1)


def run_face(face_det, enhancer, embedder, matcher, id_mgr,
             face_queue: queue.Queue, pipeline: PipelineState) -> None:
    from ..identification import config as id_cfg

    embed_at: dict[int, int] = {}
    cumulative_face: dict[int, FacePersonState] = {}
    last_seen_t: dict[int, float] = {}
    frame_num = 0
    GRACE_PERIOD_SECS = 3.0

    while True:
        try:
            result: YOLOResult = face_queue.get(timeout=1.0)
        except queue.Empty:
            continue

        frame_num += 1
        now = time.time()
        active = set(result.track_ids)
        new_active: dict[int, FacePersonState] = {}
        frame_sims: dict[int, float] = {}

        # [ID Flip 대응] Handover 발생 여부 체크
        for tid in list(embed_at.keys()):
            if tid not in active:
                new_id = pipeline.pop_handover(tid)
                if new_id and new_id in active:
                    id_mgr.handover(tid, new_id)
                    if tid in embed_at:
                        embed_at[new_id] = embed_at.pop(tid)
                    if tid in last_seen_t:
                        last_seen_t[new_id] = last_seen_t.pop(tid)

        # bbox가 겹치는 track은 이 프레임 임베딩 건너뜀
        overlap_skip: set[int] = set()
        boxes = result.boxes_xyxy
        if len(boxes) >= 2:
            iou_mat = pairwise_iou(boxes)
            for idx_i, tid_i in enumerate(result.track_ids):
                for idx_j in range(idx_i + 1, len(result.track_ids)):
                    if iou_mat[idx_i, idx_j] > id_cfg.OVERLAP_IOU_THRESH:
                        overlap_skip.add(tid_i)
                        overlap_skip.add(result.track_ids[idx_j])

        # 프레임당 MAX_EMBED_PER_FRAME 명만 임베딩: 가장 오래된(overdue) 순으로 선택
        overdue_sorted = sorted(
            [
                (frame_num - embed_at.get(tid, -id_cfg.EMBED_INTERVAL), tid)
                for tid in result.track_ids
                if tid not in overlap_skip
                and frame_num - embed_at.get(tid, -id_cfg.EMBED_INTERVAL) >= id_cfg.EMBED_INTERVAL
            ],
            reverse=True,
        )
        embed_this_frame = {tid for _, tid in overdue_sorted[:MAX_EMBED_PER_FRAME]}

        boxes_by_tid = dict(zip(result.track_ids, result.boxes_xyxy))

        for tid, box in zip(result.track_ids, result.boxes_xyxy):
            bbox = tuple(map(int, box))
            last_seen_t[tid] = now
            
            if tid in overlap_skip:
                pid, sim = None, 0.0
            elif tid in embed_this_frame:
                embed_at[tid] = frame_num
                other_boxes = [b for t, b in boxes_by_tid.items() if t != tid]
                pid, sim = match_face(result.frame, bbox,
                                      face_det, enhancer, embedder, matcher,
                                      other_boxes=other_boxes)
                thresh = matcher.similarity_thresh
                if pid:
                    print(f"[Face] track={tid}  sim={sim:.3f} / thresh={thresh:.2f}  → {pid}")
                elif sim > 0:
                    print(f"[Face] track={tid}  sim={sim:.3f} / thresh={thresh:.2f}  미매칭")
                else:
                    print(f"[Face] track={tid}  얼굴없음")
            else:
                pid, sim = None, 0.0

            frame_sims[tid] = sim
            identity = id_mgr.vote(tid, pid)
            new_active[tid] = FacePersonState(
                track_id=tid,
                person_id=identity.person_id,
                confidence=identity.confidence,
                similarity=sim,
                bbox=bbox,
            )

        # 동일 person_id를 가진 track 중 similarity 낮은 쪽 초기화
        cleared = id_mgr.resolve_conflicts(frame_sims)
        for tid in cleared:
            if tid in new_active:
                new_active[tid] = FacePersonState(
                    track_id=tid, person_id=None, confidence=0.0,
                    similarity=new_active[tid].similarity, bbox=new_active[tid].bbox,
                )

        # UI 유지를 위해 cumulative_face 업데이트
        for tid, state in new_active.items():
            cumulative_face[tid] = state
        
        # 사라진 트랙 중 유예 기간 지난 것 삭제
        for tid in list(cumulative_face.keys()):
            if tid not in active and (now - last_seen_t.get(tid, 0)) > GRACE_PERIOD_SECS:
                cumulative_face.pop(tid, None)
                embed_at.pop(tid, None)
                last_seen_t.pop(tid, None)

        id_mgr.cleanup(active)
        pipeline.set_face(cumulative_face)
