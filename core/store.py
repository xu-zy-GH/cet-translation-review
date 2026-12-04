"""本地数据存储。

用单个 JSON 文件装全部练习记录，写入走「临时文件 + 原子替换」，
避免程序被强杀时把记录写坏。并发靠文件级读写锁。
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SESSIONS_PATH = DATA_DIR / "sessions.json"
SETTINGS_PATH = DATA_DIR / "settings.json"
BACKUP_DIR = DATA_DIR / "backups"

MAX_SESSIONS = 200

_lock = threading.RLock()

DEFAULT_SETTINGS = {
    "level": "cet6",
    "mode": "translate",
    "fontFamily": "Times New Roman",
    "fontSize": 17,
    "lineHeight": 2.0,
}


def _ensure_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path, fallback):
    if not path.exists():
        return fallback
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError):
        # 文件损坏时留个备份，避免用户数据被静默清空
        try:
            _ensure_dir()
            BACKUP_DIR.mkdir(exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(path, BACKUP_DIR / f"{path.stem}-{stamp}.json")
        except OSError:
            pass
        return fallback


def _write_json(path: Path, payload) -> None:
    """原子写入：先写 .tmp 再 os.replace。"""
    _ensure_dir()
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ------------------------------------------------------------
# 练习记录
# ------------------------------------------------------------

def load_sessions() -> list[dict]:
    with _lock:
        data = _read_json(SESSIONS_PATH, {"version": 1, "sessions": []})
        return data.get("sessions", []) if isinstance(data, dict) else []


def save_sessions(sessions: list[dict]) -> None:
    with _lock:
        # 只保留最近 MAX_SESSIONS 轮
        trimmed = sessions[-MAX_SESSIONS:]
        _write_json(SESSIONS_PATH, {"version": 1, "sessions": trimmed})


def add_session(session: dict) -> dict:
    with _lock:
        sessions = load_sessions()
        sessions.append(session)
        save_sessions(sessions)
        return session


def update_session(session_id: str, patch: dict) -> dict | None:
    with _lock:
        sessions = load_sessions()
        for item in sessions:
            if item.get("id") == session_id:
                item.update(patch)
                save_sessions(sessions)
                return item
        return None


def delete_session(session_id: str) -> bool:
    with _lock:
        sessions = load_sessions()
        kept = [s for s in sessions if s.get("id") != session_id]
        if len(kept) == len(sessions):
            return False
        save_sessions(kept)
        return True


def get_session(session_id: str) -> dict | None:
    for item in load_sessions():
        if item.get("id") == session_id:
            return item
    return None


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ------------------------------------------------------------
# 界面设置（字体等）
# ------------------------------------------------------------

def load_settings() -> dict:
    with _lock:
        data = _read_json(SETTINGS_PATH, {})
        merged = dict(DEFAULT_SETTINGS)
        if isinstance(data, dict):
            merged.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        return merged


def save_settings(patch: dict) -> dict:
    with _lock:
        current = load_settings()
        for k, v in (patch or {}).items():
            if k in DEFAULT_SETTINGS:
                current[k] = v
        _write_json(SETTINGS_PATH, current)
        return current
