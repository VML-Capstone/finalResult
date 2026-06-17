from __future__ import annotations

import json
import os
import threading
import time

import cv2
import numpy as np
from fastapi import FastAPI, Query, Request, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import CLIP_DIR, PHOTOS_DIR
from .notifier import delete_subscription, upsert_subscription
from .state import PipelineState

_CAM_TIMEOUT = 5.0


def create_app(
    cam_pipelines: dict[str, tuple[PipelineState, list, threading.RLock]],
    supabase=None,
) -> FastAPI:
    """
    cam_pipelines: {cam_id: (pipeline, latest_raw, raw_lock)}
      예) {"1": (pipeline1, raw1, lock1), "2": (pipeline2, raw2, lock2)}
    """
    app = FastAPI(title="통합 파이프라인")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
    )

    # ── 카메라별 연결 상태 추적 ──────────────────────────────────────────────
    _cam_state: dict[str, dict] = {
        cid: {
            "last_frame_t": [0.0],
            "connected":    [False],
            "frame_count":  [0],
            "heartbeat_t":  [time.time()],
            "location":     [""],
        }
        for cid in cam_pipelines
    }

    def _watch_connections():
        while True:
            time.sleep(2.0)
            now = time.time()
            for cid, cs in _cam_state.items():
                if cs["connected"][0] and now - cs["last_frame_t"][0] > _CAM_TIMEOUT:
                    cs["connected"][0] = False
                    print(f"[Camera:{cid}] 연결 끊김")

    threading.Thread(target=_watch_connections, daemon=True, name="cam-watcher").start()

    # ── 환자 캐시 (모든 파이프라인 갱신) ────────────────────────────────────
    def _patient_cache_loop():
        for pipeline, _, _ in cam_pipelines.values():
            pipeline.load_patients(supabase)
        while True:
            time.sleep(30)
            for pipeline, _, _ in cam_pipelines.values():
                pipeline.load_patients(supabase)

    if supabase:
        threading.Thread(target=_patient_cache_loop, daemon=True, name="patient-cache").start()

    # ── 대기 화면 ────────────────────────────────────────────────────────────
    _wait_img = np.zeros((480, 640, 3), dtype=np.uint8)
    cv2.putText(_wait_img, "Waiting for camera...",
                (120, 240), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (200, 200, 200), 2)
    _, _wait_buf = cv2.imencode(".jpg", _wait_img)
    _wait_frame = _wait_buf.tobytes()

    _stream_headers = {
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma":        "no-cache",
        "Expires":       "0",
        "X-Accel-Buffering": "no",
    }

    # ── 프레임 수신 ──────────────────────────────────────────────────────────
    @app.post("/push_frame")
    async def push_frame(request: Request, cam: str = Query(default="1"), location: str = Query(default="")):
        body = await request.body()
        if not body:
            return JSONResponse({"ok": False}, status_code=400)

        entry = cam_pipelines.get(cam)
        if entry is None:
            return JSONResponse({"ok": False, "error": f"unknown cam={cam}"}, status_code=400)

        pipeline, latest_raw, raw_lock = entry
        now = time.time()
        cs  = _cam_state[cam]

        if location:
            cs["location"][0] = location

        if not cs["connected"][0]:
            cs["connected"][0]   = True
            cs["heartbeat_t"][0] = now
            cs["frame_count"][0] = 0
            print(f"[Camera:{cam}] 연결됨 ({request.client.host if request.client else '?'})")

        cs["last_frame_t"][0] = now
        cs["frame_count"][0] += 1

        elapsed = now - cs["heartbeat_t"][0]
        if elapsed >= 60.0:
            fps = cs["frame_count"][0] / elapsed
            print(f"[Camera:{cam}] 수신 중 | {fps:.1f} fps")
            cs["frame_count"][0]  = 0
            cs["heartbeat_t"][0]  = now

        with raw_lock:
            latest_raw[0] = bytes(body)
        pipeline.push_raw_frame(body)
        return {"ok": True}

    # ── MJPEG 스트림 ─────────────────────────────────────────────────────────
    _client_counts: dict[str, list[int]] = {cid: [0] for cid in cam_pipelines}
    _client_lock = threading.Lock()

    def _mjpeg(cam_id: str):
        pipeline, _, _ = cam_pipelines[cam_id]
        with _client_lock:
            _client_counts[cam_id][0] += 1
        print(f"[Stream:{cam_id}] 클라이언트 연결: 현재 {_client_counts[cam_id][0]}개")
        try:
            while True:
                frame = pipeline.get_frame(timeout=0.1)
                out   = frame if frame is not None else _wait_frame
                yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + out + b"\r\n")
                if frame is None:
                    time.sleep(0.5)
        except GeneratorExit:
            pass
        finally:
            with _client_lock:
                _client_counts[cam_id][0] -= 1
            print(f"[Stream:{cam_id}] 클라이언트 해제: 현재 {_client_counts[cam_id][0]}개")

    @app.get("/video_feed")
    def video_feed():
        """cam=1 어노테이션 스트림 (하위 호환)."""
        return StreamingResponse(_mjpeg("1"), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers=_stream_headers)

    @app.get("/video_feed/{cam_id}")
    def video_feed_cam(cam_id: str):
        if cam_id not in cam_pipelines:
            return JSONResponse({"error": f"unknown cam={cam_id}"}, status_code=404)
        return StreamingResponse(_mjpeg(cam_id), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers=_stream_headers)

    # ── 상태 API ─────────────────────────────────────────────────────────────
    @app.get("/api/stream_status")
    def stream_status():
        return {cid: _client_counts[cid][0] for cid in cam_pipelines}

    @app.get("/api/cameras")
    def api_cameras():
        active = sum(1 for cs in _cam_state.values() if cs["connected"][0])
        return {"active": active}

    @app.get("/api/status")
    def api_status():
        return JSONResponse(cam_pipelines["1"][0].get_status())

    @app.get("/api/status/{cam_id}")
    def api_status_cam(cam_id: str):
        if cam_id not in cam_pipelines:
            return JSONResponse({"error": f"unknown cam={cam_id}"}, status_code=404)
        status = cam_pipelines[cam_id][0].get_status()
        status["location"] = _cam_state[cam_id]["location"][0]
        return JSONResponse(status)

    @app.get("/api/objects")
    def api_objects():
        return JSONResponse(cam_pipelines["1"][0].get_status())

    @app.get("/api/skeleton")
    def skeleton_status():
        return {"enabled": cam_pipelines["1"][0].skeleton_enabled()}

    @app.post("/api/skeleton/toggle")
    def skeleton_toggle():
        return {"enabled": cam_pipelines["1"][0].toggle_skeleton()}

    @app.get("/reset")
    def reset():
        for pipeline, _, _ in cam_pipelines.values():
            pipeline.set_fall({})
            pipeline.set_face({})
        return {"ok": True}

    @app.get("/api/clips")
    def list_clips():
        clips = []
        if not os.path.isdir(CLIP_DIR):
            return JSONResponse({"clips": []})
        for name in sorted(os.listdir(CLIP_DIR), reverse=True):
            if not name.endswith(".mp4"):
                continue
            mp4_path  = os.path.join(CLIP_DIR, name)
            json_path = mp4_path.replace(".mp4", ".json")
            meta: dict = {}
            if os.path.isfile(json_path):
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                except Exception:
                    pass
            clips.append({
                "filename":   name,
                "video_url":  f"/clips/{name}",
                "fall_time":  meta.get("fall_time"),
                "track_id":   meta.get("track_id"),
                "patient":    meta.get("patient"),
                "camera_no":  meta.get("camera_no"),
                "size_bytes": os.path.getsize(mp4_path),
            })
        return JSONResponse({"clips": clips})

    @app.post("/push/subscribe")
    async def push_subscribe(request: Request):
        body = await request.json()
        nurse_id = body.get("nurse_id")
        endpoint = body.get("endpoint")
        p256dh   = body.get("p256dh")
        auth     = body.get("auth")
        if not all([nurse_id, endpoint, p256dh, auth]):
            return JSONResponse({"error": "필수 필드 누락"}, status_code=400)
        upsert_subscription(nurse_id, endpoint, p256dh, auth)
        return {"ok": True}

    @app.post("/push/unsubscribe")
    async def push_unsubscribe(request: Request):
        body = await request.json()
        endpoint = body.get("endpoint")
        if not endpoint:
            return JSONResponse({"error": "endpoint 누락"}, status_code=400)
        delete_subscription(endpoint)
        return {"ok": True}

    @app.post("/api/upload-photo")
    async def upload_photo(
        file: UploadFile = File(...),
        patientId: str   = Form(...),
        server_url: str  = Form(""),
    ):
        patient_dir = os.path.join(PHOTOS_DIR, str(patientId))
        os.makedirs(patient_dir, exist_ok=True)

        ext = os.path.splitext(file.filename)[1] or ".jpg"
        save_path = os.path.join(patient_dir, f"profile{ext}")

        contents = await file.read()
        with open(save_path, "wb") as f:
            f.write(contents)

        base = server_url.rstrip("/") if server_url else ""
        url  = f"{base}/photos/{patientId}/profile{ext}"
        return JSONResponse({"url": url})

    os.makedirs(CLIP_DIR, exist_ok=True)
    app.mount("/clips", StaticFiles(directory=CLIP_DIR), name="clips")

    os.makedirs(PHOTOS_DIR, exist_ok=True)
    app.mount("/photos", StaticFiles(directory=PHOTOS_DIR), name="photos")

    return app
