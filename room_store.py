import os, json, time, threading
from typing import Any, Dict

ROOM_DIR = os.environ.get("BEER_ROOM_DIR", "/tmp/beer_rooms")
os.makedirs(ROOM_DIR, exist_ok=True)
_lock = threading.Lock()

def _path(code: str) -> str:
    return os.path.join(ROOM_DIR, f"{code}.json")

def load(code: str) -> Dict[str, Any]:
    p = _path(code)
    if not os.path.exists(p):
        return {}
    with _lock:
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

def save(code: str, data: Dict[str, Any]) -> None:
    p = _path(code)
    tmp = p + ".tmp"
    with _lock:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)