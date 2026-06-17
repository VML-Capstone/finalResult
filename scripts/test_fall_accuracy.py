"""
낙상 감지 강건성 검증 스크립트
영상을 서버에 프레임 단위로 전송하고, Precision/Recall/F1 측정

사용법:
  python scripts/test_fall_accuracy.py --video test_videos/fall_elderly.mp4 --label fall
  python scripts/test_fall_accuracy.py --video test_videos/multi_person_walk.mp4 --label normal
  python scripts/test_fall_accuracy.py --all   # test_videos/ 내 모든 영상 자동 처리
"""
import argparse
import json
import time
import threading
from collections import defaultdict
from pathlib import Path

import cv2
import requests
import psutil
import os

SERVER = "http://localhost:5001"
RESULTS_DIR = Path(__file__).parent.parent / "test_results"
RESULTS_DIR.mkdir(exist_ok=True)

# 영상 이름에 'fall'이 포함되면 낙상 영상으로 간주 (자동 레이블)
AUTO_LABEL_RULES = {
    "fall": "fall",
    "normal": "normal",
    "walk": "normal",
    "crowd": "normal",
    "hallway": "normal",
}


def infer_label(video_name: str) -> str:
    name_lower = video_name.lower()
    for kw, label in AUTO_LABEL_RULES.items():
        if kw in name_lower:
            return label
    return "unknown"


def send_video(video_path: Path, fps_limit: float = 15.0, verbose: bool = True) -> dict:
    """영상을 프레임 단위로 /push_frame에 전송하고, 감지 결과 수집"""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        print(f"[ERROR] 영상 열기 실패: {video_path}")
        return {}

    total_frames  = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    src_fps       = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_skip    = max(1, int(src_fps / fps_limit))

    print(f"\n{'='*60}")
    print(f"영상: {video_path.name}")
    print(f"  총 프레임: {total_frames}, 원본 FPS: {src_fps:.1f}")
    print(f"  전송 FPS: ~{fps_limit:.0f} (frame_skip={frame_skip})")

    detection_timeline = []  # (timestamp, fall_detected, track_count, max_score)
    frame_idx   = 0
    sent_frames = 0
    fall_events = []

    interval = 1.0 / fps_limit

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        frame_idx += 1

        if frame_idx % frame_skip != 0:
            continue

        # JPEG 인코딩
        encode_params = [cv2.IMWRITE_JPEG_QUALITY, 80]
        _, buf = cv2.imencode(".jpg", frame, encode_params)
        jpeg_bytes = buf.tobytes()

        t_send = time.time()
        try:
            resp = requests.post(f"{SERVER}/push_frame", data=jpeg_bytes,
                                 headers={"Content-Type": "image/jpeg"}, timeout=2.0)
        except requests.RequestException as e:
            print(f"  [WARN] 전송 실패: {e}")
            continue

        # 상태 폴링
        try:
            status_resp = requests.get(f"{SERVER}/api/status", timeout=1.0)
            status = status_resp.json()
        except Exception:
            status = {"tracks": []}

        tracks = status.get("tracks", [])
        fall_detected = any(t.get("fall_status") == "FALL!!" for t in tracks)
        max_score = max((t.get("fall_score", 0) for t in tracks), default=0)
        track_count = len(tracks)

        record = {
            "frame": frame_idx,
            "timestamp": t_send,
            "fall_detected": fall_detected,
            "track_count": track_count,
            "max_score": round(max_score, 4),
        }
        detection_timeline.append(record)

        if fall_detected:
            fall_events.append(frame_idx)
            if verbose:
                print(f"  [FALL!!] 프레임 {frame_idx}, 점수={max_score:.3f}, tracks={track_count}")

        sent_frames += 1
        elapsed = time.time() - t_send
        sleep_t = max(0.0, interval - elapsed)
        if sleep_t > 0:
            time.sleep(sleep_t)

    cap.release()
    print(f"  전송 완료: {sent_frames}프레임, FALL 이벤트 {len(fall_events)}건")
    return {
        "timeline": detection_timeline,
        "fall_events": fall_events,
        "sent_frames": sent_frames,
    }


def compute_metrics(result: dict, gt_label: str) -> dict:
    """
    gt_label: 'fall' 또는 'normal'
    - fall 영상이면 1건 이상 감지 = TP, 0건 = FN
    - normal 영상이면 감지 0건 = TN, 1건 이상 = FP
    """
    fall_events = result.get("fall_events", [])
    detected = len(fall_events) > 0

    if gt_label == "fall":
        tp = 1 if detected else 0
        fn = 0 if detected else 1
        fp = 0
        tn = 0
    elif gt_label == "normal":
        tp = 0
        fn = 0
        fp = 1 if detected else 0
        tn = 0 if detected else 1
    else:
        tp = fn = fp = tn = 0

    precision = tp / (tp + fp) if (tp + fp) > 0 else None
    recall    = tp / (tp + fn) if (tp + fn) > 0 else None
    if precision is not None and recall is not None and (precision + recall) > 0:
        f1 = 2 * precision * recall / (precision + recall)
    else:
        f1 = None

    return {
        "gt_label": gt_label,
        "detected": detected,
        "fall_events": len(fall_events),
        "TP": tp, "FP": fp, "TN": tn, "FN": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def run_all_videos(video_dir: Path, fps_limit: float = 15.0):
    """test_videos/ 내 모든 영상 실행"""
    videos = sorted(video_dir.glob("*.mp4"))
    if not videos:
        print(f"[ERROR] {video_dir} 에 mp4 파일 없음")
        return

    all_results = []
    agg = {"TP": 0, "FP": 0, "TN": 0, "FN": 0}

    for vp in videos:
        label = infer_label(vp.stem)
        print(f"\n[처리] {vp.name} → 레이블: {label}")

        result = send_video(vp, fps_limit=fps_limit)
        metrics = compute_metrics(result, label)

        for k in ("TP", "FP", "TN", "FN"):
            agg[k] += metrics[k]

        entry = {"video": vp.name, **metrics}
        all_results.append(entry)

        print(f"  결과: TP={metrics['TP']} FP={metrics['FP']} TN={metrics['TN']} FN={metrics['FN']}")
        if metrics["precision"] is not None:
            print(f"  Precision={metrics['precision']:.3f}  Recall={metrics['recall']:.3f}  F1={metrics['f1']:.3f}")

    # 전체 집계
    tp, fp, tn, fn = agg["TP"], agg["FP"], agg["TN"], agg["FN"]
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall    = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0

    summary = {
        "videos_tested": len(videos),
        "aggregate": agg,
        "overall_precision": round(precision, 4),
        "overall_recall": round(recall, 4),
        "overall_f1": round(f1, 4),
        "details": all_results,
    }

    out_path = RESULTS_DIR / f"accuracy_{int(time.time())}.json"
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2))

    print("\n" + "="*60)
    print("[ 전체 결과 요약 ]")
    print(f"  테스트 영상 수: {len(videos)}")
    print(f"  TP={tp}  FP={fp}  TN={tn}  FN={fn}")
    print(f"  Precision : {precision:.4f}")
    print(f"  Recall    : {recall:.4f}")
    print(f"  F1 Score  : {f1:.4f}")
    print(f"\n  결과 저장: {out_path}")


def run_single_video(video_path: Path, label: str, fps_limit: float = 15.0):
    result  = send_video(video_path, fps_limit=fps_limit)
    metrics = compute_metrics(result, label)

    out_path = RESULTS_DIR / f"accuracy_{video_path.stem}_{int(time.time())}.json"
    combined = {"video": video_path.name, **metrics, "timeline": result.get("timeline", [])}
    out_path.write_text(json.dumps(combined, ensure_ascii=False, indent=2))

    print("\n[ 결과 ]")
    for k, v in metrics.items():
        if k != "gt_label":
            print(f"  {k}: {v}")
    print(f"  결과 저장: {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="낙상 감지 정확도 측정")
    parser.add_argument("--video", type=str, help="테스트할 영상 경로")
    parser.add_argument("--label", type=str, choices=["fall", "normal"], help="영상 실제 레이블")
    parser.add_argument("--all", action="store_true", help="test_videos/ 내 모든 영상 처리")
    parser.add_argument("--fps", type=float, default=15.0, help="전송 FPS (기본 15)")
    args = parser.parse_args()

    VIDEO_DIR = Path(__file__).parent.parent / "test_videos"

    if args.all:
        run_all_videos(VIDEO_DIR, fps_limit=args.fps)
    elif args.video:
        vp = Path(args.video)
        label = args.label or infer_label(vp.stem)
        print(f"레이블 자동 감지: {label}")
        run_single_video(vp, label, fps_limit=args.fps)
    else:
        parser.print_help()
