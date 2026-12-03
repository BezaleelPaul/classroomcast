"""SQLite persistence for settings, sessions and local events.

SQLite is used only for small persistent state. Live media never touches it.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .util import iso_now

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  profile TEXT NOT NULL,
  state TEXT NOT NULL,
  reason TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  level TEXT NOT NULL,
  source TEXT NOT NULL,
  message TEXT NOT NULL,
  data TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""

DEFAULTS: dict[str, Any] = {
    "profile": "balanced",
    "auto_quality": True,
    "camera_source": "",
    "camera_transport": "tcp",
    "viewer_requires_pin": False,
    "engine": "ffmpeg",
    "audio_source": "auto",
}


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- settings -----------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is None:
            return DEFAULTS.get(key, default)
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, json.dumps(value), iso_now()),
            )
            self._conn.commit()

    def all_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key,value FROM settings").fetchall()
        out = dict(DEFAULTS)
        for row in rows:
            try:
                out[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                out[row["key"]] = row["value"]
        return out

    # ---- sessions -----------------------------------------------------
    def start_session(self, session_id: str, profile: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions(id,started_at,profile,state) VALUES(?,?,?,?)",
                (session_id, iso_now(), profile, "live"),
            )
            self._conn.commit()

    def end_session(self, session_id: str, reason: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET ended_at=?, state=?, reason=? WHERE id=?",
                (iso_now(), "ended", reason, session_id),
            )
            self._conn.commit()

    def last_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    # ---- events -------------------------------------------------------
    def add_event(self, level: str, source: str, message: str, data: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO events(ts,level,source,message,data) VALUES(?,?,?,?,?)",
                (iso_now(), level, source, message, json.dumps(data) if data else None),
            )
            # Bound the table to keep the classroom laptop's disk usage flat.
            self._conn.execute(
                "DELETE FROM events WHERE id < (SELECT MAX(id) - 5000 FROM events)"
            )
            self._conn.commit()

    def recent_events(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            if item.get("data"):
                try:
                    item["data"] = json.loads(item["data"])
                except json.JSONDecodeError:
                    pass
            result.append(item)
        return list(reversed(result))
