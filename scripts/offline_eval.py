"""
오프라인 낙상 감지 정확도 평가 스크립트
HTTP 서버 의존 없이 모델을 직접 로드해 평가

사용법:
  python scripts/offline_eval.py --all
  python scripts/offline_eval.py --video test_videos/fall_elderly.mp4 --label fall
  python scripts/offline_eval.py --clips               # 기존 fall_clips/ 재평가
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

# 프로젝트 루트 경로 추가
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

# 필요한 환경변수 로드
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

# TF GPU 메모리 동적 할당 (TF_USE_LEGACY_KERAS 는 import 전에 설정 필수)
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("TF_USE_LEGACY_KERAS", "1")
import tensorflow as tf
for gpu in tf.config.list_physical_devices("GPU"):
    try:
        tf.config.experimental.set_memory_growth(gpu, True)
    except Exception:
        pass

RESULTS_DIR = ROOT / "test_results"
RESULTS_DIR.mkdir(exist_ok=True)

# ── 설정 ──────────────────────────────────────────────────────────────────────
YOLO_PATH = str(ROOT / "models/pose/yolo26m-pose.pt")
LPN_PATH  = str(ROOT / "models/fall/0408new_lpn_cv_60_legacy.h5")
TCN_PATH  = str(ROOT / "models/fall/0408tcn_8layer_pure_ntu.h5")
BYTETRACK = str(ROOT / "models/pose/bytetrack_elder.yaml")

FALL_THRESHOLD  = 0.65
MIN_FALL_FRAMES = 10
SEND_FPS        = 15.0  # 처리 FPS

# 자동 레이블 규칙 (파일명 기반)
LABEL_RULES = {
    "fall": "fall", "senior": "fall", "elderly": "fall",
    "walk": "normal", "crowd": "normal", "hallway": "normal", "normal": "normal",
}


def infer_label(name: str) -> str:
    for kw, lbl in LABEL_RULES.items():
        if kw in name.lower():
            return lbl
    return "unknown"


def load_models():
    print("[모델 로드] YOLO Pose...")
    from ultralytics import YOLO
    yolo = YOLO(YOLO_PATH)

    print("[모델 로드] LPN + TCN...")
    lpn = tf.keras.models.load_model(LPN_PATH, compile=False)
    tcn = tf.keras.models.load_model(TCN_PATH, compile=False)
    print("[모델 로드] 완료\n")
    return yolo, lpn, tcn


# ── 원본 FallDetector 임포트 (동일 로직 보장) ────────────────────────────────
from backend.pipeline.fall_detector import FallDetector as OfflineFallDetector


def eval_video(video_path: Path, yolo, lpn, tcn,
               fps_limit: float = SEND_FPS, verbose: bool = True) -> dict:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        print(f"  [ERROR] 영상 열기 실패: {video_path}")
        return {"fall_events": [], "sent_frames": 0, "error": "open_failed"}

    src_fps    = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f    = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    frame_skip = max(1, int(src_fps / fps_limit))

    print(f"  처리: {total_f}프레임, {src_fps:.0f}fps, skip={frame_skip}")

    detector   = OfflineFallDetector(lpn, tcn)
    fall_events = []
    prev_status: dict[int, str] = {}
    frame_idx   = 0
    sent        = 0
    t0 = time.time()

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        frame_idx += 1
        if frame_idx % frame_skip != 0:
            continue

        results = yolo.track(
            frame, persist=True, verbose=False,
            conf=0.25, iou=0.5, agnostic_nms=True,
            classes=[0], tracker=BYTETRACK, imgsz=416,
        )
        sent += 1

        r = results[0]
        if r.boxes is not None and r.boxes.id is not None:
            track_ids  = r.boxes.id.int().cpu().tolist()
            boxes_xyxy = r.boxes.xyxy.cpu().numpy()
            kpts_all   = (r.keypoints.xy.cpu().numpy()
                          if r.keypoints is not None
                          else np.zeros((len(track_ids), 17, 2)))
        else:
            track_ids  = []
            boxes_xyxy = np.zeros((0, 4))
            kpts_all   = np.zeros((0, 17, 2))

        active = set(track_ids)
        for tid, kp17, box in zip(track_ids, kpts_all, boxes_xyxy):
            bbox   = tuple(map(int, box))
            state  = detector.update(tid, kp17, bbox)
            status = state.status
            if status == "FALL!!" and prev_status.get(tid) != "FALL!!":
                fall_events.append({"frame": frame_idx, "track_id": tid,
                                    "score": round(state.score, 4)})
                if verbose:
                    print(f"    [FALL!!] frame={frame_idx} track={tid} score={state.score:.3f}")
            prev_status[tid] = status

        detector.cleanup(active)
        for tid in set(prev_status) - active:
            prev_status.pop(tid, None)

    cap.release()
    elapsed = time.time() - t0
    print(f"  완료: {sent}프레임 처리, {elapsed:.1f}초 ({sent/elapsed:.1f}fps)")
    print(f"  낙상 이벤트: {len(fall_events)}건")
    return {"fall_events": fall_events, "sent_frames": sent}


def compute_metrics(result: dict, gt_label: str) -> dict:
    fall_events = result.get("fall_events", [])
    detected = len(fall_events) > 0
    if gt_label == "fall":
        tp, fn, fp, tn = (1, 0, 0, 0) if detected else (0, 1, 0, 0)
    elif gt_label == "normal":
        tp, fn, fp, tn = (0, 0, 1, 0) if detected else (0, 0, 0, 1)
    else:
        tp = fn = fp = tn = 0

    prec = tp / (tp + fp) if (tp + fp) > 0 else None
    rec  = tp / (tp + fn) if (tp + fn) > 0 else None
    f1   = (2 * prec * rec / (prec + rec)) if (prec and rec and prec + rec > 0) else None
    return {"gt_label": gt_label, "detected": detected,
            "fall_events": len(fall_events),
            "TP": tp, "FP": fp, "TN": tn, "FN": fn,
            "precision": prec, "recall": rec, "f1": f1}


def run_all(video_dir: Path, yolo, lpn, tcn):
    videos = sorted(video_dir.glob("*.mp4"))
    if not videos:
        print(f"[ERROR] {video_dir} 에 mp4 없음")
        return

    agg = {"TP": 0, "FP": 0, "TN": 0, "FN": 0}
    all_results = []

    for vp in videos:
        label = infer_label(vp.stem)
        print(f"\n{'='*55}")
        print(f"[평가] {vp.name}  →  레이블: {label}")
        result  = eval_video(vp, yolo, lpn, tcn)
        metrics = compute_metrics(result, label)
        for k in ("TP", "FP", "TN", "FN"):
            agg[k] += metrics[k]
        entry = {"video": vp.name, **metrics}
        all_results.append(entry)
        print(f"  TP={metrics['TP']} FP={metrics['FP']} TN={metrics['TN']} FN={metrics['FN']}")
        if metrics["precision"] is not None:
            print(f"  Precision={metrics['precision']:.3f}  Recall={metrics['recall']:.3f}  F1={metrics['f1']:.3f}")

    tp, fp, tn, fn = agg["TP"], agg["FP"], agg["TN"], agg["FN"]
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall    = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    summary = {
        "videos_tested": len(videos),
        "aggregate": agg,
        "overall_precision": round(precision, 4),
        "overall_recall": round(recall, 4),
        "overall_f1": round(f1, 4),
        "details": all_results,
    }
    out_path = RESULTS_DIR / f"offline_accuracy_{int(time.time())}.json"
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2))

    print("\n" + "="*55)
    print("[ 최종 결과 ]")
    print(f"  테스트 영상 수:  {len(videos)}")
    print(f"  TP={tp}  FP={fp}  TN={tn}  FN={fn}")
    print(f"  Precision : {precision:.4f}")
    print(f"  Recall    : {recall:.4f}")
    print(f"  F1 Score  : {f1:.4f}")
    print(f"\n  결과 저장: {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="오프라인 낙상 감지 평가")
    parser.add_argument("--all",   action="store_true", help="test_videos/ 전체 평가")
    parser.add_argument("--video", type=str, help="단일 영상 경로")
    parser.add_argument("--label", type=str, choices=["fall", "normal"])
    parser.add_argument("--fps",   type=float, default=15.0)
    args = parser.parse_args()

    VIDEO_DIR = ROOT / "test_videos"

    print("모델 로드 중...")
    yolo, lpn, tcn = load_models()

    if args.all:
        run_all(VIDEO_DIR, yolo, lpn, tcn)
    elif args.video:
        vp    = Path(args.video)
        label = args.label or infer_label(vp.stem)
        print(f"\n[평가] {vp.name} → 레이블: {label}")
        result  = eval_video(vp, yolo, lpn, tcn, fps_limit=args.fps)
        metrics = compute_metrics(result, label)
        print("\n[ 결과 ]")
        for k, v in metrics.items():
            print(f"  {k}: {v}")
    else:
        parser.print_help()
