"""
테스트용 영상 다운로드 스크립트
낙상 감지 테스트 / 다중 인원 테스트용 영상을 yt-dlp로 다운로드
"""
import subprocess
import sys
from pathlib import Path

OUT_DIR = Path(__file__).parent.parent / "test_videos"
OUT_DIR.mkdir(exist_ok=True)

# 검색어 → 저장 파일명 (낙상 시뮬레이션, 다중인원, 정상 보행)
QUERIES = [
    ("ytsearch1:elderly fall simulation detection", "fall_elderly"),
    ("ytsearch1:person fall down floor accident", "fall_generic"),
    ("ytsearch1:multiple people walking corridor surveillance", "multi_person_walk"),
    ("ytsearch1:crowded hallway security camera footage", "crowd_hallway"),
    ("ytsearch1:senior citizen stumble fall", "fall_senior"),
]

def download(query: str, name: str) -> bool:
    out_path = OUT_DIR / f"{name}.mp4"
    if out_path.exists():
        print(f"[SKIP] {name}.mp4 이미 존재")
        return True

    print(f"\n[다운로드] {name} ← \"{query}\"")
    cmd = [
        "yt-dlp",
        "--format", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]",
        "--merge-output-format", "mp4",
        "--max-filesize", "100m",
        "--no-playlist",
        "-o", str(out_path),
        query,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0 and out_path.exists():
        size_mb = out_path.stat().st_size / 1024 / 1024
        print(f"  완료: {out_path.name} ({size_mb:.1f} MB)")
        return True
    else:
        print(f"  실패: {result.stderr[-300:] if result.stderr else '알 수 없는 오류'}")
        return False

if __name__ == "__main__":
    print(f"저장 경로: {OUT_DIR}")
    ok = fail = 0
    for query, name in QUERIES:
        if download(query, name):
            ok += 1
        else:
            fail += 1

    print(f"\n완료: {ok}개 성공, {fail}개 실패")
    print(f"저장된 파일: {list(OUT_DIR.glob('*.mp4'))}")
