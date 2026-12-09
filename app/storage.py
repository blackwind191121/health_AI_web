"""把案例和對話紀錄存成 JSON 檔，放在專案外的私人資料夾。"""
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config

# 同一時間只讓一個請求讀寫檔案，避免互相蓋掉
_lock = threading.RLock()


def _write_json(path: Path, data) -> None:
    """先寫到暫存檔再改名，寫到一半當機也不會留下壞掉的檔案。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


# ---------- 案例：每位學員只保留最新的一個 ----------

def _case_path(user_id: int) -> Path:
    return config.private_dir() / "cases" / f"{int(user_id)}.json"


def save_case(user_id: int, case: dict) -> None:
    with _lock:
        _write_json(_case_path(user_id), case)


def load_case(user_id: int) -> dict | None:
    """還沒生成過案例時回傳 None。"""
    with _lock:
        case = _read_json(_case_path(user_id), None)
    return case if case and case.get("meta", {}).get("case_id") else None


# ---------- 對話紀錄：一回合一個檔案 ----------

def _log_path(user_id: int, training_key: str) -> Path:
    safe_key = re.sub(r"[^A-Za-z0-9_.-]", "_", training_key)
    return config.private_dir() / "logs" / f"log_{int(user_id)}_{safe_key}.json"


def _append(user_id: int, training_key: str, entry: dict) -> None:
    path = _log_path(user_id, training_key)
    with _lock:
        entries = _read_json(path, [])
        entries.append({**entry, "ts": datetime.now(timezone.utc).isoformat()})
        _write_json(path, entries)


def add_learner_line(user_id: int, training_key: str, to_role: str, text: str) -> None:
    """學員說的話。to_role 是說話的對象，之後才知道要放進誰的對話。"""
    _append(user_id, training_key, {"kind": "chat", "role": "user", "npc_role": to_role, "user_chat": text, "npc_chat": None})


def add_npc_line(user_id: int, training_key: str, role: str, text: str) -> None:
    _append(user_id, training_key, {"kind": "chat", "role": role, "npc_role": role, "user_chat": None, "npc_chat": text})


def add_event(user_id: int, training_key: str, event_type: str, payload=None) -> None:
    _append(user_id, training_key, {"kind": "event", "type": event_type, "payload": payload})


def read_log(user_id: int, training_key: str) -> list[dict]:
    with _lock:
        return _read_json(_log_path(user_id, training_key), [])


def clear_log(user_id: int, training_key: str) -> None:
    with _lock:
        _log_path(user_id, training_key).unlink(missing_ok=True)


# ---------- 練習紀錄：每按一次「開始」就是新的一回合，給教師端查看 ----------

def _round_path(user_id: int, round_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", round_id)
    return config.private_dir() / "rounds" / str(int(user_id)) / f"{safe_id}.json"


def save_round(user_id: int, round_id: str, info: dict) -> None:
    with _lock:
        _write_json(_round_path(user_id, round_id), info)


def update_round(user_id: int, round_id: str, changes: dict) -> None:
    path = _round_path(user_id, round_id)
    with _lock:
        _write_json(path, {**_read_json(path, {"round_id": round_id}), **changes})


def load_round(user_id: int, round_id: str) -> dict | None:
    with _lock:
        return _read_json(_round_path(user_id, round_id), None)


def list_rounds(user_id: int) -> list[dict]:
    """新的在前。"""
    folder = config.private_dir() / "rounds" / str(int(user_id))
    with _lock:
        rounds = [_read_json(path, None) for path in folder.glob("*.json")]
    return sorted(filter(None, rounds), key=lambda r: r.get("started_at", ""), reverse=True)
