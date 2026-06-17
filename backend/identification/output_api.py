"""Module 10: Output API — Flask 기반 MJPEG 스트림 + REST + SSE 이벤트."""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, Response, jsonify, render_template_string
from PIL import Image, ImageDraw, ImageFont

from . import config

# ── 한글 폰트 로더 ─────────────────────────────────────────────────────────────
_FONT_PATH = str(Path(__file__).parent.parent.parent / "assets/NotoSansCJKkr.otf")
_font_cache: dict[int, ImageFont.FreeTypeFont] = {}

def _get_font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _font_cache:
        try:
            _font_cache[size] = ImageFont.truetype(_FONT_PATH, size)
        except Exception:
            _font_cache[size] = ImageFont.load_default()
    return _font_cache[size]


def _put_text_kr(
    img_bgr: np.ndarray,
    text: str,
    pos: tuple[int, int],
    font_size: int = 22,
    text_color: tuple = (255, 255, 255),
    bg_color: tuple | None = None,
) -> np.ndarray:
    """PIL 로 한글을 렌더링하여 BGR numpy 배열에 합성한다."""
    pil = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil)
    font = _get_font(font_size)

    x, y = pos
    if bg_color is not None:
        bbox = draw.textbbox((x, y), text, font=font)
        pad = 3
        draw.rectangle(
            (bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad),
            fill=bg_color[::-1],   # RGB
        )
    draw.text((x, y), text, font=font, fill=text_color[::-1])  # RGB
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


# ── 공유 상태 ──────────────────────────────────────────────────────────────────

@dataclass
class TrackState:
    track_id: int
    person_id: str | None
    confidence: float
    bbox: tuple[int, int, int, int]
    similarity: float = 0.0
    last_seen: float = 0.0


class SharedState:
    """파이프라인 ↔ Flask 간 스레드 안전 공유 상태."""

    def __init__(self):
        self._lock         = threading.RLock()
        self._frame: bytes | None = None          # 최신 어노테이션 JPEG
        self._tracks: dict[int, TrackState] = {}
        self._event_queue: queue.Queue[dict] = queue.Queue(maxsize=100)

    def push_frame(self, annotated_jpeg: bytes) -> None:
        with self._lock:
            self._frame = annotated_jpeg

    def get_frame(self) -> bytes | None:
        with self._lock:
            return self._frame

    def update_track(self, state: TrackState) -> None:
        with self._lock:
            prev = self._tracks.get(state.track_id)
            self._tracks[state.track_id] = state

        # person_id가 바뀔 때만 SSE 이벤트 발행
        if prev is None or prev.person_id != state.person_id:
            try:
                self._event_queue.put_nowait({
                    "type":       "identity_update",
                    "track_id":   state.track_id,
                    "person_id":  state.person_id,
                    "confidence": round(state.confidence, 3),
                    "similarity": round(state.similarity, 3),
                    "bbox":       list(state.bbox),
                    "timestamp":  state.last_seen,
                })
            except queue.Full:
                pass

    def remove_stale(self, active_ids: set[int], max_age: float = 3.0) -> None:
        now = time.time()
        with self._lock:
            stale = [tid for tid, s in self._tracks.items()
                     if tid not in active_ids and now - s.last_seen > max_age]
            for tid in stale:
                del self._tracks[tid]

    def get_status(self) -> dict:
        with self._lock:
            return {
                "timestamp": time.time(),
                "tracks": [
                    {
                        "track_id":   s.track_id,
                        "person_id":  s.person_id,
                        "confidence": round(s.confidence, 3),
                        "similarity": round(s.similarity, 3),
                        "bbox":       list(s.bbox),
                    }
                    for s in self._tracks.values()
                ],
            }

    def pop_event(self, timeout: float = 0.5) -> dict | None:
        try:
            return self._event_queue.get(timeout=timeout)
        except queue.Empty:
            return None


# ── 프레임 어노테이터 ──────────────────────────────────────────────────────────

_COLOR_CONFIRMED = (0, 220, 0)   # BGR 초록
_COLOR_UNKNOWN   = (0, 140, 255) # BGR 주황

def annotate(frame: np.ndarray, state: SharedState) -> np.ndarray:
    """TrackedPerson 상태를 프레임에 오버레이한다. 한글 이름은 PIL로 렌더링."""
    out = frame.copy()
    with state._lock:
        tracks = list(state._tracks.values())

    for s in tracks:
        x1, y1, x2, y2 = s.bbox
        color = _COLOR_CONFIRMED if s.person_id else _COLOR_UNKNOWN
        cv2.rectangle(out, (x1, y1), (x2, y2), color, 2)

        label = s.person_id or f"Unknown #{s.track_id}"
        if s.similarity > 0:
            label += f"  {s.similarity:.2f}"

        font_size  = max(18, min(28, (x2 - x1) // 6))
        label_y    = max(y1 - font_size - 6, 2)
        out = _put_text_kr(
            out, label,
            pos=(x1 + 2, label_y),
            font_size=font_size,
            text_color=(255, 255, 255),
            bg_color=color,
        )

    return out


# ── Flask 앱 ──────────────────────────────────────────────────────────────────

_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>입소자 식별 모니터</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #0f1117; color: #e0e0e0; font-family: 'Segoe UI', sans-serif; display: flex; flex-direction: column; align-items: center; padding: 24px 16px; }
  h1   { font-size: 1.3rem; color: #fff; margin-bottom: 16px; }
  img  { max-width: 100%; border-radius: 10px; border: 2px solid #333; }
  #status { margin-top: 16px; width: 100%; max-width: 640px; }
  .track { display: flex; justify-content: space-between; align-items: center;
           background: #1a1d27; border-radius: 8px; padding: 10px 14px; margin-bottom: 8px; }
  .name  { font-size: 1rem; font-weight: 600; }
  .meta  { font-size: 0.8rem; color: #888; }
  .confirmed { color: #4ecb71; }
  .unknown   { color: #f0a060; }
  #log { margin-top: 16px; max-width: 640px; width: 100%;
         background: #1a1d27; border-radius: 8px; padding: 12px;
         font-size: 0.75rem; color: #888; height: 120px; overflow-y: auto; }
</style>
</head>
<body>
<h1>입소자 실시간 식별</h1>
<img src="/video_feed" alt="stream">
<div id="status"><p style="color:#555;text-align:center;padding:16px">대기 중...</p></div>
<div id="log"></div>

<script>
const statusDiv = document.getElementById('status');
const logDiv    = document.getElementById('log');

function renderStatus(tracks) {
  if (!tracks.length) {
    statusDiv.innerHTML = '<p style="color:#555;text-align:center;padding:16px">감지된 인물 없음</p>';
    return;
  }
  statusDiv.innerHTML = tracks.map(t => `
    <div class="track">
      <span class="name ${t.person_id ? 'confirmed' : 'unknown'}">
        ${t.person_id || 'Unknown #' + t.track_id}
      </span>
      <span class="meta">Track ${t.track_id} &nbsp;|&nbsp; 유사도 ${(t.similarity*100).toFixed(1)}% &nbsp;|&nbsp; 신뢰 ${(t.confidence*100).toFixed(0)}%</span>
    </div>`).join('');
}

function addLog(msg) {
  const p = document.createElement('p');
  p.textContent = '[' + new Date().toLocaleTimeString() + '] ' + msg;
  logDiv.prepend(p);
  while (logDiv.children.length > 50) logDiv.removeChild(logDiv.lastChild);
}

// SSE 연결
const es = new EventSource('/events');
es.onmessage = e => {
  try {
    const d = JSON.parse(e.data);
    if (d.type === 'identity_update') {
      addLog(`Track ${d.track_id} → ${d.person_id || 'Unknown'} (${(d.similarity*100).toFixed(1)}%)`);
    }
  } catch {}
};

// 상태 폴링 (1초)
async function poll() {
  try {
    const r = await fetch('/status');
    const d = await r.json();
    renderStatus(d.tracks || []);
  } catch {}
}
setInterval(poll, 1000);
poll();
</script>
</body>
</html>"""


def create_app(state: SharedState) -> Flask:
    app = Flask(__name__)

    @app.route("/")
    def index():
        return render_template_string(_HTML)

    @app.route("/status")
    def status():
        return jsonify(state.get_status())

    def _gen_mjpeg():
        while True:
            # MJPEG 스트림 생성 루프에서 주기적으로 오래된 트랙 제거 (예: 10프레임마다)
            state.remove_stale(set(), max_age=5.0)  # active_ids가 비어있어도 age 기반으로 제거
            frame_bytes = state.get_frame()
            if frame_bytes is None:
                time.sleep(0.03)
                continue
            yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                   + frame_bytes + b"\r\n")
            time.sleep(0.03)

    @app.route("/video_feed")
    def video_feed():
        return Response(_gen_mjpeg(),
                        mimetype="multipart/x-mixed-replace; boundary=frame")

    def _gen_sse():
        while True:
            event = state.pop_event(timeout=1.0)
            if event is None:
                yield "data: {}\n\n"
                continue
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    @app.route("/events")
    def events():
        return Response(_gen_sse(), mimetype="text/event-stream")

    return app


def start_api(state: SharedState, host: str = config.API_HOST, port: int = config.API_PORT) -> threading.Thread:
    """Flask API 서버를 백그라운드 데몬 스레드로 시작한다."""
    import logging
    log = logging.getLogger("werkzeug")
    log.setLevel(logging.ERROR)

    app = create_app(state)
    t = threading.Thread(
        target=lambda: app.run(host=host, port=port,
                               debug=False, threaded=True, use_reloader=False),
        daemon=True,
    )
    t.start()
    return t
