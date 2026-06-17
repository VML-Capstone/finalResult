#!/usr/bin/env python3
# enroll_server.py
"""
얼굴 등록 서버 — FastAPI
기동 순서: enroll_server 먼저 → pose_engine 후

의존: pip install fastapi uvicorn python-multipart ncnn numpy opencv-python
"""
import os
import signal
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List

import cv2
import ncnn
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.responses import HTMLResponse, JSONResponse

from backend.identification.db_utils import append_to_db, load_db, remove_from_db

# ── 경로 설정 ─────────────────────────────────────────────────────────────────
DB_BIN         = "face_db/db.bin"
DB_LABELS      = "face_db/labels.txt"
PID_FILE       = "pose_engine.pid"
SCRFD_PARAM    = "models/face/scrfd_500m_kps.param"
SCRFD_BIN      = "models/face/scrfd_500m_kps.bin"
MFACENET_PARAM = "models/face/mobilefacenet.param"
MFACENET_BIN   = "models/face/mobilefacenet.bin"

SCRFD_INPUT    = 160
CONF_THRESH    = 0.50
NMS_THRESH     = 0.40
MIN_FILES             = 3
MIN_VALID_FACE        = 3
MIN_ENROLL_LAPLACIAN  = 80.0
MIN_ENROLL_FACE_SIZE  = 60

# ArcFace 표준 기준점 (112×112)
DST_PTS = np.array([
    [38.29, 51.69], [73.53, 51.50], [56.02, 71.74],
    [41.55, 92.37], [70.73, 92.38],
], dtype=np.float32)


# ── 추론 유틸 ─────────────────────────────────────────────────────────────────

def _mat_channel_np(mat: ncnn.Mat, c: int) -> np.ndarray:
    """ncnn.Mat 채널 c를 (h, w) numpy 배열로 변환"""
    return np.array(mat.channel(c)).reshape(mat.h, mat.w)


def _nms(faces: list) -> list:
    faces = sorted(faces, key=lambda f: -f["conf"])
    keep = []
    for f in faces:
        suppressed = False
        for k in keep:
            ax1, ay1 = f["bbox"][0], f["bbox"][1]
            ax2, ay2 = ax1 + f["bbox"][2], ay1 + f["bbox"][3]
            bx1, by1 = k["bbox"][0], k["bbox"][1]
            bx2, by2 = bx1 + k["bbox"][2], by1 + k["bbox"][3]
            inter = max(0, min(ax2, bx2) - max(ax1, bx1)) * \
                    max(0, min(ay2, by2) - max(ay1, by1))
            union = f["bbox"][2] * f["bbox"][3] + k["bbox"][2] * k["bbox"][3] - inter
            if inter / (union + 1e-5) > NMS_THRESH:
                suppressed = True
                break
        if not suppressed:
            keep.append(f)
    return keep


def _detect_largest_face(net: ncnn.Net, img_bgr: np.ndarray):
    """SCRFD로 이미지에서 가장 큰 얼굴 검출 → (bbox, lm5) 반환, 없으면 (None, None)"""
    h, w = img_bgr.shape[:2]
    scale = min(SCRFD_INPUT / w, SCRFD_INPUT / h)
    new_w, new_h = int(w * scale), int(h * scale)
    pad_x = (SCRFD_INPUT - new_w) // 2
    pad_y = (SCRFD_INPUT - new_h) // 2

    canvas = np.zeros((SCRFD_INPUT, SCRFD_INPUT, 3), dtype=np.uint8)
    canvas[pad_y:pad_y + new_h, pad_x:pad_x + new_w] = cv2.resize(img_bgr, (new_w, new_h))

    mat_in = ncnn.Mat.from_pixels(canvas, ncnn.Mat.PixelType.PIXEL_BGR2RGB,
                                  SCRFD_INPUT, SCRFD_INPUT)
    mat_in.substract_mean_normalize([], [1 / 255.0] * 3)

    ex = net.create_extractor()
    ex.input("input.1", mat_in)

    faces = []
    for stride in (8, 16, 32):
        fw = SCRFD_INPUT // stride
        fh = SCRFD_INPUT // stride

        ret_s, score_mat = ex.extract(f"score_{stride}")
        ret_b, bbox_mat  = ex.extract(f"bbox_{stride}")
        ret_k, kps_mat   = ex.extract(f"kps_{stride}")
        if ret_s != 0 or ret_b != 0 or ret_k != 0:
            continue

        jj, ii = np.meshgrid(np.arange(fw), np.arange(fh))
        cx = (jj + 0.5) * stride
        cy = (ii + 0.5) * stride

        for q in range(2):
            score_ch = _mat_channel_np(score_mat, q)
            mask = score_ch >= CONF_THRESH
            if not mask.any():
                continue

            cx_v = cx[mask];  cy_v = cy[mask]
            conf_v = score_ch[mask]

            l = _mat_channel_np(bbox_mat, q * 4 + 0)[mask] * stride
            t = _mat_channel_np(bbox_mat, q * 4 + 1)[mask] * stride
            r = _mat_channel_np(bbox_mat, q * 4 + 2)[mask] * stride
            b = _mat_channel_np(bbox_mat, q * 4 + 3)[mask] * stride

            x1 = (cx_v - l - pad_x) / scale
            y1 = (cy_v - t - pad_y) / scale
            x2 = (cx_v + r - pad_x) / scale
            y2 = (cy_v + b - pad_y) / scale

            lm_xs = np.stack([
                (_mat_channel_np(kps_mat, q * 10 + p * 2)[mask] * stride + cx_v - pad_x) / scale
                for p in range(5)], axis=1)
            lm_ys = np.stack([
                (_mat_channel_np(kps_mat, q * 10 + p * 2 + 1)[mask] * stride + cy_v - pad_y) / scale
                for p in range(5)], axis=1)

            for i in range(len(conf_v)):
                faces.append({
                    "bbox": [float(x1[i]), float(y1[i]),
                             float(x2[i] - x1[i]), float(y2[i] - y1[i])],
                    "conf": float(conf_v[i]),
                    "lm":   np.stack([lm_xs[i], lm_ys[i]], axis=1),  # (5,2)
                })

    faces = _nms(faces)
    if not faces:
        return None, None

    best = max(faces, key=lambda f: f["bbox"][2] * f["bbox"][3])
    return best["bbox"], best["lm"].astype(np.float32)


def _align_face(img_bgr: np.ndarray, lm5: np.ndarray) -> np.ndarray | None:
    """5점 랜드마크 → 112×112 affine warp"""
    M, _ = cv2.estimateAffinePartial2D(lm5, DST_PTS)
    if M is None:
        return None
    return cv2.warpAffine(img_bgr, M, (112, 112),
                          flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REFLECT)


def _is_enrollable(img_bgr: np.ndarray, bbox: list) -> bool:
    """블러·크기 품질 체크 — 통과해야 등록에 사용"""
    w, h = int(bbox[2]), int(bbox[3])
    if min(w, h) < MIN_ENROLL_FACE_SIZE:
        return False
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var()) >= MIN_ENROLL_LAPLACIAN


def _extract_embedding(net: ncnn.Net, aligned_bgr: np.ndarray) -> np.ndarray:
    """AdaFace(가용 시) 또는 MobileFaceNet 으로 L2 정규화 embedding 추출."""
    if _face_embedder is not None:
        emb = _face_embedder.embed(aligned_bgr)
        if emb is not None:
            return emb
    # 폴백: NCNN MobileFaceNet
    mat_in = ncnn.Mat.from_pixels(aligned_bgr, ncnn.Mat.PixelType.PIXEL_BGR2RGB, 112, 112)
    ex = net.create_extractor()
    ex.input("data", mat_in)
    _, emb_mat = ex.extract("fc1")
    emb = np.array(emb_mat).flatten().astype(np.float32)
    emb /= np.linalg.norm(emb) + 1e-10
    return emb


def _notify_pose_engine() -> bool:
    """SIGUSR1로 pose_engine에 DB 핫리로드 신호 전송"""
    try:
        pid = int(Path(PID_FILE).read_text().strip())
        os.kill(pid, signal.SIGUSR1)
        return True
    except Exception as e:
        print(f"[WARN] pose_engine 신호 전송 실패: {e}")
        return False


# ── FastAPI 앱 ────────────────────────────────────────────────────────────────
scrfd_net     = ncnn.Net()
mfacenet      = ncnn.Net()
_face_embedder = None   # AdaFace 로드 성공 시 설정


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _face_embedder

    scrfd_net.opt.use_vulkan_compute = False
    scrfd_net.opt.num_threads = 2
    scrfd_net.load_param(SCRFD_PARAM)
    scrfd_net.load_model(SCRFD_BIN)

    mfacenet.opt.use_vulkan_compute = False
    mfacenet.opt.num_threads = 2
    mfacenet.load_param(MFACENET_PARAM)
    mfacenet.load_model(MFACENET_BIN)

    # AdaFace 임베더 로드 시도 (없으면 MobileFaceNet 폴백)
    try:
        import sys, os
        sys.path.insert(0, os.path.dirname(__file__))
        from backend.identification.face_embedder import FaceEmbedder
        _face_embedder = FaceEmbedder()
        print(f"[enroll_server] 임베더: {_face_embedder.model_name} ({_face_embedder.embedding_dim}-dim)")
    except Exception as e:
        print(f"[enroll_server] AdaFace 로드 실패 → MobileFaceNet 사용: {e}")

    Path("face_db").mkdir(exist_ok=True)
    print("[enroll_server] 모델 로드 완료, 서버 시작")
    yield
    print("[enroll_server] 종료")


app = FastAPI(title="Face Enroll Server", lifespan=lifespan)


_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>얼굴 등록</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: 'Segoe UI', sans-serif; background: #0f1117; color: #e0e0e0; min-height: 100vh; padding: 32px 16px; }
  h1 { font-size: 1.5rem; margin-bottom: 24px; color: #fff; }
  h2 { font-size: 1.1rem; margin-bottom: 12px; color: #aaa; }
  .card { background: #1a1d27; border-radius: 12px; padding: 24px; margin-bottom: 24px; max-width: 640px; }
  label { display: block; font-size: 0.85rem; color: #aaa; margin-bottom: 6px; }
  input[type=text] { width: 100%; padding: 10px 14px; background: #0f1117; border: 1px solid #333; border-radius: 8px; color: #fff; font-size: 1rem; outline: none; }
  input[type=text]:focus { border-color: #4f8ef7; }
  .drop-zone { border: 2px dashed #333; border-radius: 10px; padding: 32px; text-align: center; cursor: pointer; margin: 16px 0; transition: border-color .2s; }
  .drop-zone:hover, .drop-zone.active { border-color: #4f8ef7; background: #1e2233; }
  .drop-zone p { color: #888; font-size: 0.9rem; pointer-events: none; }
  .drop-zone p span { color: #4f8ef7; text-decoration: underline; }
  input[type=file] { display: none; }
  .previews { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
  .previews img { width: 80px; height: 80px; object-fit: cover; border-radius: 6px; border: 2px solid #333; }
  .file-count { font-size: 0.8rem; color: #888; margin-top: 4px; }
  button.primary { width: 100%; padding: 12px; background: #4f8ef7; color: #fff; border: none; border-radius: 8px; font-size: 1rem; cursor: pointer; margin-top: 8px; transition: background .2s; }
  button.primary:hover { background: #3a7de8; }
  button.primary:disabled { background: #2a3a5a; color: #555; cursor: default; }
  .msg { padding: 10px 14px; border-radius: 8px; font-size: 0.9rem; margin-top: 12px; display: none; }
  .msg.ok  { background: #1a3a2a; color: #4ecb71; border: 1px solid #2a6a3a; }
  .msg.err { background: #3a1a1a; color: #f06060; border: 1px solid #6a2a2a; }
  .person-list { list-style: none; }
  .person-list li { display: flex; align-items: center; justify-content: space-between; padding: 10px 14px; background: #0f1117; border-radius: 8px; margin-bottom: 8px; }
  .person-list li .name { font-size: 0.95rem; }
  button.del { background: #3a1a1a; color: #f06060; border: 1px solid #6a2a2a; border-radius: 6px; padding: 4px 12px; font-size: 0.8rem; cursor: pointer; }
  button.del:hover { background: #6a2a2a; }
  .empty { color: #555; font-size: 0.9rem; text-align: center; padding: 20px 0; }
  progress { width: 100%; height: 4px; border-radius: 2px; margin-top: 8px; display: none; accent-color: #4f8ef7; }
</style>
</head>
<body>
<h1>얼굴 등록 관리</h1>

<div class="card">
  <h2>새 인물 등록</h2>
  <label>이름</label>
  <input type="text" id="nameInput" placeholder="예) 홍길동" autocomplete="off">

  <div class="drop-zone" id="dropZone">
    <p>사진을 드래그하거나 <span>클릭해서 선택</span> (최소 3장)</p>
    <input type="file" id="fileInput" multiple accept="image/*">
  </div>
  <div class="previews" id="previews"></div>
  <div class="file-count" id="fileCount"></div>
  <progress id="prog"></progress>
  <button class="primary" id="enrollBtn" disabled>등록</button>
  <div class="msg" id="msg"></div>
</div>

<div class="card">
  <h2>등록된 인물</h2>
  <ul class="person-list" id="personList"></ul>
</div>

<script>
const dropZone   = document.getElementById('dropZone');
const fileInput  = document.getElementById('fileInput');
const previews   = document.getElementById('previews');
const fileCount  = document.getElementById('fileCount');
const enrollBtn  = document.getElementById('enrollBtn');
const nameInput  = document.getElementById('nameInput');
const msg        = document.getElementById('msg');
const prog       = document.getElementById('prog');
let selectedFiles = [];

dropZone.addEventListener('click', () => fileInput.click());
dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('active'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('active'));
dropZone.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('active');
  addFiles(Array.from(e.dataTransfer.files));
});
fileInput.addEventListener('change', () => addFiles(Array.from(fileInput.files)));
nameInput.addEventListener('input', updateBtn);

function addFiles(files) {
  files.filter(f => f.type.startsWith('image/')).forEach(f => {
    if (!selectedFiles.find(x => x.name === f.name && x.size === f.size))
      selectedFiles.push(f);
  });
  renderPreviews();
}

function renderPreviews() {
  previews.innerHTML = '';
  selectedFiles.forEach((f, i) => {
    const img = document.createElement('img');
    img.src = URL.createObjectURL(f);
    img.title = f.name;
    img.onclick = () => { selectedFiles.splice(i, 1); renderPreviews(); };
    img.style.cursor = 'pointer';
    img.title = f.name + ' (클릭하여 제거)';
    previews.appendChild(img);
  });
  fileCount.textContent = selectedFiles.length ? `${selectedFiles.length}장 선택됨 (이미지 클릭 시 제거)` : '';
  updateBtn();
}

function updateBtn() {
  enrollBtn.disabled = !(nameInput.value.trim() && selectedFiles.length >= 3);
}

function showMsg(text, type) {
  msg.textContent = text; msg.className = 'msg ' + type; msg.style.display = 'block';
  setTimeout(() => msg.style.display = 'none', 4000);
}

enrollBtn.addEventListener('click', async () => {
  const name = nameInput.value.trim();
  if (!name || selectedFiles.length < 3) return;

  const fd = new FormData();
  fd.append('name', name);
  selectedFiles.forEach(f => fd.append('files', f));

  enrollBtn.disabled = true;
  prog.style.display = 'block'; prog.removeAttribute('value');

  try {
    const res = await fetch('/enroll', { method: 'POST', body: fd });
    const data = await res.json();
    if (res.ok) {
      showMsg(`✓ "${name}" 등록 완료 (사용된 사진: ${data.faces_used}장)`, 'ok');
      nameInput.value = ''; selectedFiles = []; renderPreviews();
      loadPersons();
    } else {
      showMsg('오류: ' + (data.detail || JSON.stringify(data)), 'err');
    }
  } catch(e) { showMsg('네트워크 오류: ' + e, 'err'); }
  finally { prog.style.display = 'none'; enrollBtn.disabled = false; updateBtn(); }
});

async function loadPersons() {
  const res  = await fetch('/persons');
  const data = await res.json();
  const list = document.getElementById('personList');
  if (!data.persons || data.persons.length === 0) {
    list.innerHTML = '<div class="empty">등록된 인물이 없습니다</div>';
    return;
  }
  list.innerHTML = data.persons.map(p => `
    <li>
      <span class="name">${escHtml(p)}</span>
      <button class="del" onclick="deletePerson('${escHtml(p)}')">삭제</button>
    </li>`).join('');
}

async function deletePerson(name) {
  if (!confirm('"' + name + '" 을(를) 삭제하시겠습니까?')) return;
  const res = await fetch('/persons/' + encodeURIComponent(name), { method: 'DELETE' });
  if (res.ok) loadPersons();
  else showMsg('삭제 실패', 'err');
}

function escHtml(s) { return s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

loadPersons();
</script>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
async def index():
    return _HTML


@app.post("/enroll", status_code=status.HTTP_200_OK)
async def enroll(
    name:  str               = Form(...),
    files: List[UploadFile]  = File(...),
):
    if len(files) < MIN_FILES:
        raise HTTPException(
            status_code=422,
            detail=f"최소 {MIN_FILES}장 필요 (받은 수: {len(files)})",
        )

    embeddings = []
    for uf in files:
        data = await uf.read()
        arr  = np.frombuffer(data, np.uint8)
        img  = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            continue

        bbox, lm5 = _detect_largest_face(scrfd_net, img)
        if lm5 is None:
            continue

        if not _is_enrollable(img, bbox):
            continue

        aligned = _align_face(img, lm5)
        if aligned is None:
            continue

        emb = _extract_embedding(mfacenet, aligned)
        embeddings.append(emb)

    if len(embeddings) < MIN_VALID_FACE:
        raise HTTPException(
            status_code=422,
            detail=f"유효한 얼굴이 부족합니다 (검출: {len(embeddings)}, 최소: {MIN_VALID_FACE})",
        )

    avg_emb = np.mean(embeddings, axis=0)
    avg_emb /= np.linalg.norm(avg_emb) + 1e-10

    append_to_db(name, avg_emb, DB_BIN, DB_LABELS)
    _notify_pose_engine()

    return {"status": "ok", "name": name, "faces_used": len(embeddings)}


@app.get("/persons")
async def get_persons():
    _, labels = load_db(DB_BIN, DB_LABELS)
    return {"persons": labels}


@app.delete("/persons/{name}", status_code=status.HTTP_200_OK)
async def delete_person(name: str):
    try:
        remove_from_db(name, DB_BIN, DB_LABELS)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"'{name}' 없음")
    _notify_pose_engine()
    return {"status": "ok", "deleted": name}


@app.post("/reload", status_code=status.HTTP_200_OK)
async def reload():
    ok = _notify_pose_engine()
    return {"status": "ok" if ok else "pose_engine 없음"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
