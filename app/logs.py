"""Local logging: rotating file, console and a small in-memory ring buffer."""

from __future__ import annotations

import logging
import logging.handlers
from collections import deque
from pathlib import Path

RING: deque[dict[str, str]] = deque(maxlen=400)


class RingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            RING.append(
                {
                    "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
                    "level": record.levelname,
                    "source": record.name,
                    "message": record.getMessage(),
                }
            )
        except Exception:
            pass


def setup_logging(log_dir: Path, level: int = logging.INFO) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("classroomcast")
    if root.handlers:
        return root
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "classroomcast.log", maxBytes=4 * 1024 * 1024, backupCount=3
    )
    file_handler.setFormatter(fmt)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    ring = RingHandler()
    ring.setFormatter(fmt)
    root.addHandler(file_handler)
    root.addHandler(console)
    root.addHandler(ring)
    return root


def ring_entries(limit: int = 200) -> list[dict[str, str]]:
    return list(RING)[-limit:]
