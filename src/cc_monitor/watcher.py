"""JSONL file watcher for cc-monitor."""

from __future__ import annotations

import os
import time

import json
import sys

from .config import CLAUDE_DIR, REFRESH_INTERVAL, HOOK_SCAN_MIN_INTERVAL, SESSION_LOG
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


def _log_session_end(summary: dict):
    """Append a session-end summary to the persistent log."""
    try:
        with open(SESSION_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(summary, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _run_one_watcher_cycle():
    """Single scan iteration — separated so tests can invoke it directly."""
    try:
        scan_projects()
        ended = STATE.check_session_end()
        for summary in ended:
            _log_session_end(summary)
            tokens = summary.get("total_tokens", 0)
            cost = summary.get("total_cost", 0)
            saved = summary.get("compact_saved", 0)
            msg = (
                f"cc-monitor: session ended  #{summary['session_id'][:8]}  "
                f"{tokens/1000:.1f}k tokens  ${cost:.2f}"
            )
            if saved:
                msg += f"  (compaction saved {saved/1000:.1f}k tokens)"
            print(msg, file=sys.stderr)
    except Exception as e:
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
