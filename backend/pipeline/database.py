from __future__ import annotations

import os
from datetime import datetime, timezone

from .config import CAM_ID, SUPABASE_KEY, SUPABASE_URL
from .models import FallPersonState
from .notifier import send_push_notifications


def make_supabase():
    print(f"[Supabase] 초기화 시도... URL={SUPABASE_URL[:20] if SUPABASE_URL else 'None'}...")
    if not SUPABASE_URL or not SUPABASE_KEY:
        print("[Supabase] 환경변수(SUPABASE_URL/KEY) 미설정 — DB 로깅 비활성화")
        return None
    try:
        from supabase import create_client
        client = create_client(SUPABASE_URL, SUPABASE_KEY)
        print("[Supabase] 연결 성공 (Client 생성 완료)")
        return client
    except Exception as e:
        print(f"[Supabase] 연결 실패 (Client 생성 오류): {e}")
        return None


def _cam_no() -> int:
    """CAM_ID 문자열에서 숫자 추출 (예: 'CAM_01' → 1)."""
    import re
    m = re.search(r"\d+", CAM_ID)
    return int(m.group()) if m else 1


def _resolve_patient_id(client, name: str | None) -> str | None:
    """환자 이름으로 patients 테이블의 UUID를 조회한다."""
    if not name:
        return None
    try:
        res = client.table("patients").select("id").eq("name", name).limit(1).execute()
        if res.data:
            uuid = res.data[0]["id"]
            print(f"[Supabase] 환자 식별 성공: {name} -> {uuid}")
            return uuid
        else:
            print(f"[Supabase] 환자 조회 실패: '{name}' 이름의 환자가 DB에 없음")
    except Exception as e:
        print(f"[Supabase] 환자 조회 중 예외 발생 (name={name}): {e}")
    return None


def log_fall(client, track_id: int, state: FallPersonState,
             face_states: dict) -> None:
    fc           = face_states.get(track_id)
    patient_name = fc.person_id if fc else None
    cam_no       = _cam_no()

    print(f"[FALL] 감지됨! track={track_id} score={state.score:.3f} patient={patient_name or '미식별'}")

    # 1. 푸시 알림
    send_push_notifications(patient_name, cam_no)

    # 2. 데이터베이스 기록
    if client is None:
        print("[Supabase] Client가 None입니다. DB 기록을 건너뜁니다. (환경변수 확인 필요)")
        return

    patient_uuid = _resolve_patient_id(client, patient_name)

    payload = {
        "camera_no":  cam_no,
        "fall_time":  datetime.now(timezone.utc).isoformat(),
        "patient_id": patient_uuid,
        "status":     "미확인",
    }

    print(f"[Supabase] 로그 삽입 시도: {payload}")

    try:
        res = client.table("danger_detections").insert(payload).execute()
        if res.data:
            print(f"[Supabase] 낙상 기록 성공 ─ ID: {res.data[0].get('id')}")
        else:
            print(f"[Supabase] 낙상 기록 응답에 데이터가 없음 (성공 여부 불분명): {res}")
    except Exception as e:
        print(f"[Supabase] 낙상 로그 삽입 실패! 에러: {e}")
        import traceback
        traceback.print_exc()

    # 환자 상태를 즉시 '위험'으로 상향
    if patient_uuid:
        try:
            client.table("patients").update({"status": "위험"}).eq("id", patient_uuid).execute()
            print(f"[Supabase] 환자 상태 → 위험 (id={patient_uuid})")
        except Exception as e:
            print(f"[Supabase] 환자 상태 업데이트 실패: {e}")
