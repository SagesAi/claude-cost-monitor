"""Configuration and constants for cc-monitor."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime

CLAUDE_DIR = Path.home() / ".claude" / "projects"
HOOK_PORT = 7723
REFRESH_INTERVAL = 2  # seconds
HOOK_SCAN_MIN_INTERVAL = 0.3  # seconds, to avoid scan storms on burst hooks
HOOK_SERVER_LOG = CLAUDE_DIR.parent / "cc-monitor-hook-server.log"
SESSION_LOG = CLAUDE_DIR.parent / "cc-monitor-sessions.jsonl"


def append_hook_server_log(message: str):
    try:
        ts = datetime.now().isoformat(timespec="seconds")
        with HOOK_SERVER_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{ts} {message}\n")
    except OSError:
        pass
