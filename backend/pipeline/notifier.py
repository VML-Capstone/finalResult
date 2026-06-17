from __future__ import annotations

import json
import threading
from pathlib import Path

from pywebpush import WebPushException, webpush

from .config import VAPID_EMAIL, VAPID_PRIVATE_KEY

_SUBS_FILE = Path(__file__).parent.parent.parent / "push_subscriptions.json"
_file_lock = threading.Lock()


def _load_subs() -> list[dict]:
    if not _SUBS_FILE.exists():
        return []
    try:
        return json.loads(_SUBS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_subs(subs: list[dict]) -> None:
    _SUBS_FILE.write_text(
        json.dumps(subs, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def upsert_subscription(nurse_id: str, endpoint: str, p256dh: str, auth: str) -> None:
    with _file_lock:
        subs = _load_subs()
        subs = [s for s in subs if not (s["nurse_id"] == nurse_id and s["endpoint"] == endpoint)]
        subs.append({"nurse_id": nurse_id, "endpoint": endpoint, "p256dh": p256dh, "auth": auth})
        _save_subs(subs)


def delete_subscription(endpoint: str) -> None:
    with _file_lock:
        subs = [s for s in _load_subs() if s["endpoint"] != endpoint]
        _save_subs(subs)


def _do_send(payload: dict) -> None:
    with _file_lock:
        subs = _load_subs()

    stale: list[str] = []
    for sub in subs:
        try:
            webpush(
                subscription_info={
                    "endpoint": sub["endpoint"],
                    "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
                },
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_EMAIL},
            )
        except WebPushException as e:
            if e.response is not None and e.response.status_code in (404, 410):
                stale.append(sub["endpoint"])
            else:
                print(f"[Push] 전송 실패 (nurse={sub.get('nurse_id', '?')}): {e}")
        except Exception as e:
            print(f"[Push] 예외: {e}")

    for ep in stale:
        delete_subscription(ep)
        print(f"[Push] 만료 구독 삭제: {ep[:50]}…")


def send_push_notifications(patient_name: str | None, cam_no: int) -> None:
    if not VAPID_PRIVATE_KEY:
        return
    payload = {
        "title": "⚠️ 낙상 감지!",
        "body": f"환자: {patient_name or '미식별'} | CAM_{str(cam_no).zfill(2)}",
        "icon": "/logo.png",
        "url": "/logs",
    }
    threading.Thread(target=_do_send, args=(payload,), daemon=True).start()
