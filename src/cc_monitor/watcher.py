"""JSONL file watcher for cc-monitor."""

from __future__ import annotations

import os
import time

from .config import CLAUDE_DIR, REFRESH_INTERVAL, HOOK_SCAN_MIN_INTERVAL
from .globals import STATE, SCAN_NOW
from .parser import parse_jsonl_file, derive_project_name


def scan_projects():
    """Discover all projects and sessions from ~/.claude/projects/"""
    if not CLAUDE_DIR.exists():
        return

    for proj_dir in CLAUDE_DIR.iterdir():
        if not proj_dir.is_dir():
            continue

        proj_path = proj_dir.name
        display   = derive_project_name(proj_path)

        jsonl_files = list(proj_dir.glob("*.jsonl"))
        # Claude can persist delegated agent usage under:
        #   <project>/<main-session-id>/subagents/*.jsonl
        # Include these files so totals match Claude's /cost output.
        jsonl_files.extend(proj_dir.glob("*/subagents/*.jsonl"))

        for jsonl_file in jsonl_files:
            session_id = jsonl_file.stem

            # Hold the lock for the entire parse so snapshot() never reads
            # partially-updated session fields.
            with STATE._lock:
                session = STATE.get_or_create_session(proj_path, display, session_id)
                parse_jsonl_file(jsonl_file, session)

            # Mark active if modified in last 5 minutes
            mtime = jsonl_file.stat().st_mtime
            session.active = (time.time() - mtime) < 300


def _run_one_watcher_cycle():
    """Single scan iteration — separated so tests can invoke it directly."""
    try:
        scan_projects()
    except Exception as e:
        import sys
        print(f"cc-monitor watcher error: {e}", file=sys.stderr)


def jsonl_watcher():
    last_scan_at = 0.0
    while True:
        _run_one_watcher_cycle()
        last_scan_at = time.time()

        # Normal mode: periodic refresh.
        # Hook mode: PostToolUse can set SCAN_NOW to wake immediately.
        woke_by_hook = SCAN_NOW.wait(REFRESH_INTERVAL)
        if woke_by_hook:
            SCAN_NOW.clear()

        # Debounce bursty hook events to keep CPU/file IO reasonable.
        elapsed = time.time() - last_scan_at
        if elapsed < HOOK_SCAN_MIN_INTERVAL:
            time.sleep(HOOK_SCAN_MIN_INTERVAL - elapsed)
