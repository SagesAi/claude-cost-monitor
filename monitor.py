#!/usr/bin/env python3
"""
cc-monitor: Claude Code token monitor
Tails JSONL logs + listens for hook events, aggregates by project.
"""

import os
import json
import time
import glob
import threading
import hashlib
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from http.server import HTTPServer, BaseHTTPRequestHandler

CLAUDE_DIR = Path.home() / ".claude" / "projects"
HOOK_PORT = 7723
REFRESH_INTERVAL = 2  # seconds
HOOK_SCAN_MIN_INTERVAL = 0.3  # seconds, to avoid scan storms on burst hooks
HOOK_SERVER_LOG = CLAUDE_DIR.parent / "cc-monitor-hook-server.log"

# Pricing per million tokens (Sonnet 4 defaults)
PRICING = {
    "claude-sonnet": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
    "claude-opus":   {"input": 15.0, "output": 75.0, "cache_read": 1.5, "cache_write": 18.75},
    "claude-haiku":  {"input": 0.8, "output": 4.0,  "cache_read": 0.08, "cache_write": 1.0},
    "default":       {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
}

def get_pricing(model: str) -> dict:
    for key in PRICING:
        if key in (model or "").lower():
            return PRICING[key]
    return PRICING["default"]

def calc_cost(usage: dict, model: str) -> float:
    p = get_pricing(model)
    inp   = usage.get("input_tokens", 0)
    out   = usage.get("output_tokens", 0)
    cr    = usage.get("cache_read_input_tokens", 0)
    cw    = usage.get("cache_creation_input_tokens", 0)
    return (inp * p["input"] + out * p["output"] +
            cr * p["cache_read"] + cw * p["cache_write"]) / 1_000_000


def normalize_timestamp(ts, default=None):
    """Convert timestamp-like values to epoch seconds as float."""
    if ts is None:
        return default

    value = None
    if isinstance(ts, (int, float)):
        value = float(ts)
    elif isinstance(ts, str):
        raw = ts.strip()
        if not raw:
            return default
        try:
            value = float(raw)
        except ValueError:
            try:
                value = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return default
    else:
        return default

    # Some systems emit millisecond epoch values.
    if value > 1e12:
        value /= 1000.0
    return value


def append_hook_server_log(message: str):
    try:
        ts = datetime.now().isoformat(timespec="seconds")
        with HOOK_SERVER_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{ts} {message}\n")
    except OSError:
        pass


def _trim_desc(text, limit=80):
    return str(text or "")[:limit]


def tool_key_for_name(tool_name: str) -> str:
    if tool_name == "Bash":
        return "bash"
    if tool_name == "Read":
        return "file_read"
    if tool_name in ("Write", "Edit", "MultiEdit"):
        return "file_write"
    if tool_name == "WebSearch":
        return "web_search"
    if tool_name == "Grep":
        return "grep"
    if tool_name == "Glob":
        return "glob"
    if tool_name == "LS":
        return "ls"
    return (tool_name or "unknown").lower()


def describe_tool_use(tool_name: str, inp: dict) -> str:
    if not isinstance(inp, dict):
        inp = {}

    if tool_name == "Bash":
        return _trim_desc(inp.get("command", ""))
    if tool_name in ("Read", "Write", "Edit", "MultiEdit"):
        return _trim_desc(inp.get("file_path", inp.get("path", "")))
    if tool_name == "WebSearch":
        return _trim_desc(inp.get("query", ""))
    if tool_name == "Grep":
        pattern = str(inp.get("pattern", "")).strip()
        path = str(inp.get("path", inp.get("file_path", ""))).strip()
        if pattern and path:
            return _trim_desc(f"{pattern} @ {path}")
        return _trim_desc(pattern or path)
    if tool_name == "Glob":
        pattern = str(inp.get("pattern", inp.get("glob", ""))).strip()
        path = str(inp.get("path", "")).strip()
        if pattern and path:
            return _trim_desc(f"{pattern} @ {path}")
        return _trim_desc(pattern or path)
    if tool_name == "LS":
        return _trim_desc(inp.get("path", ""))
    return ""

# ── Data model ─────────────────────────────────────────────────────────────

class ToolStats:
    def __init__(self):
        self.tokens = 0
        self.cost   = 0.0
        self.count  = 0

class CompactEvent:
    def __init__(self, ts, before, after):
        self.ts     = ts
        self.before = before
        self.after  = after

    @property
    def saved(self):
        return self.before - self.after

class Operation:
    def __init__(self, ts, tool, description, tokens, cost):
        self.ts          = ts
        self.tool        = tool
        self.description = description
        self.tokens      = tokens
        self.cost        = cost

class Session:
    def __init__(self, session_id: str, project_path: str):
        self.session_id   = session_id
        self.project_path = project_path
        self.started_at   = None
        self.last_seen    = None
        self.active       = False

        self.total_input   = 0
        self.total_output  = 0
        self.cache_read    = 0
        self.cache_write   = 0
        self.total_cost    = 0.0
        self.model         = ""

        # Latest request input_tokens from JSONL. This is not an exact
        # context-window measurement, but it is still useful session telemetry.
        self.context_now   = 0
        self.context_max   = 200_000

        self.tool_stats: dict[str, ToolStats] = defaultdict(ToolStats)
        self.compact_events: list[CompactEvent] = []
        self.operations: list[Operation] = []

        self.bash_count      = 0
        self.last_jsonl_pos  = 0
        # Track already-accounted usage by message id to avoid double counting
        # repeated assistant entries for the same logical message.
        self._usage_by_message_id: dict[str, tuple[int, int, int, int]] = {}
        # Keep the most recent tool_use across watcher cycles so usage that
        # lands in a later incremental read can still be attributed.
        self._last_tool_use = None

    @property
    def total_tokens(self):
        return self.total_input + self.total_output

    @property
    def compact_count(self):
        return len(self.compact_events)

class Project:
    def __init__(self, name: str, path: str):
        self.name     = name
        self.path     = path  # hashed dir name under ~/.claude/projects/
        self.sessions: dict[str, Session] = {}

    @property
    def total_tokens(self):
        return sum(s.total_tokens for s in self.sessions.values())

    @property
    def billable_tokens(self):
        return sum(
            s.total_input + s.total_output + s.cache_read + s.cache_write
            for s in self.sessions.values()
        )

    @property
    def total_cost(self):
        return sum(s.total_cost for s in self.sessions.values())

    @property
    def session_count(self):
        return len(self.sessions)

    @property
    def compact_count(self):
        return sum(s.compact_count for s in self.sessions.values())

    @property
    def active_session(self):
        for s in self.sessions.values():
            if s.active:
                return s
        return None

    def tool_totals(self):
        merged: dict[str, ToolStats] = defaultdict(ToolStats)
        for s in self.sessions.values():
            for tool, stats in s.tool_stats.items():
                merged[tool].tokens += stats.tokens
                merged[tool].cost   += stats.cost
                merged[tool].count  += stats.count
        return dict(merged)

    def compact_saved(self):
        return sum(e.saved for s in self.sessions.values()
                   for e in s.compact_events)

# ── State store ────────────────────────────────────────────────────────────

class State:
    def __init__(self):
        self.projects: dict[str, Project] = {}
        self.hook_events: list[dict] = []
        self._lock = threading.Lock()

    def get_or_create_project(self, proj_path: str, display_name: str) -> Project:
        if proj_path not in self.projects:
            self.projects[proj_path] = Project(display_name, proj_path)
        return self.projects[proj_path]

    def get_or_create_session(self, proj_path: str, display_name: str, session_id: str) -> Session:
        proj = self.get_or_create_project(proj_path, display_name)
        if session_id not in proj.sessions:
            proj.sessions[session_id] = Session(session_id, proj_path)
        return proj.sessions[session_id]

    def add_hook_event(self, event: dict):
        with self._lock:
            self.hook_events.append(event)
            if len(self.hook_events) > 500:
                self.hook_events = self.hook_events[-500:]

    def snapshot(self) -> dict:
        with self._lock:
            projects = []
            for proj in sorted(self.projects.values(), key=lambda p: -p.total_cost):
                active = proj.active_session
                tool_totals = proj.tool_totals()
                sessions = []
                for s in sorted(proj.sessions.values(),
                                 key=lambda x: normalize_timestamp(x.last_seen, default=0) or 0,
                                 reverse=True):
                    sessions.append({
                        "id":            s.session_id[:8],
                        "active":        s.active,
                        "started_at":    s.started_at,
                        "last_seen":     s.last_seen,
                        "total_tokens":  s.total_tokens,
                        "total_cost":    round(s.total_cost, 4),
                        "compact_count": s.compact_count,
                        "bash_count":    s.bash_count,
                        "context_now":   s.context_now,
                        "latest_input_tokens": s.context_now,
                        "context_max":   s.context_max,
                        "cache_read":    s.cache_read,
                        "cache_write":   s.cache_write,
                        "compact_events": [
                            {"ts": e.ts, "before": e.before, "after": e.after, "saved": e.saved}
                            for e in s.compact_events[-5:]
                        ],
                        "operations": [
                            {"ts": op.ts, "tool": op.tool,
                             "description": op.description,
                             "tokens": op.tokens, "cost": round(op.cost, 5)}
                            for op in s.operations[-20:]
                        ],
                    })

                projects.append({
                    "name":          proj.name,
                    "path":          proj.path,
                    "total_tokens":  proj.total_tokens,
                    "billable_tokens": proj.billable_tokens,
                    "total_cost":    round(proj.total_cost, 4),
                    "session_count": proj.session_count,
                    "compact_count": proj.compact_count,
                    "compact_saved": proj.compact_saved(),
                    "has_active":    active is not None,
                    "tool_totals": {
                        tool: {"tokens": s.tokens, "cost": round(s.cost, 4), "count": s.count}
                        for tool, s in tool_totals.items()
                    },
                    "sessions":      sessions,
                })

            latest_hook_ts = max(
                (normalize_timestamp(e.get("timestamp"), default=0) or 0
                 for e in self.hook_events),
                default=0
            )

            return {
                "projects":     projects,
                "total_cost_all_time": round(sum(p.total_cost for p in self.projects.values()), 4),
                "hook_ok":      len(self.hook_events) > 0 and (
                    time.time() - latest_hook_ts < 300
                ),
                "jsonl_ok":     CLAUDE_DIR.exists(),
                "updated_at":   time.time(),
            }

STATE = State()
SCAN_NOW = threading.Event()

# ── JSONL parser ───────────────────────────────────────────────────────────

def derive_project_name(proj_path_str: str) -> str:
    """Turn a Claude-encoded path into a readable project label.

    Claude Code encodes an absolute project path by replacing every '/' with '-'
    and prepending a leading '-'. We strip the user-home prefix when present,
    including both Linux-style ``-home-<user>-...`` and macOS-style
    ``-Users-<user>-...`` forms, then re-join the remaining segments so
    original hyphens in project names are preserved.
    """
    last = proj_path_str.rstrip("/").split("/")[-1]
    if not last.startswith("-"):
        return last

    # Strip the leading '-' then split on '-'
    parts = last.lstrip("-").split("-")

    # Skip the system-path prefix: typically ['home', '<user>', ...]
    # Find the index past the home/<username> prefix by skipping the first
    # segment if it's 'home' and the second segment (username), then return
    # the rest joined with '-'.
    root = parts[0].lower() if parts else ""
    if len(parts) >= 3 and root in ("home", "users"):
        meaningful = parts[2:]  # drop 'home'/'Users' and '<username>'
    elif len(parts) >= 2 and root in ("", "home", "users"):
        meaningful = parts[1:]
    else:
        meaningful = parts

    # Remove any trailing/leading empty segments
    meaningful = [p for p in meaningful if p]
    if not meaningful:
        return last

    return "-".join(meaningful)

def parse_jsonl_file(filepath: Path, session: Session):
    """Read new lines from a JSONL file and update session state."""
    try:
        with open(filepath, "r", errors="replace") as f:
            f.seek(session.last_jsonl_pos)
            new_lines = f.readlines()
            session.last_jsonl_pos = f.tell()
    except (OSError, IOError):
        return

    prev_total = session.total_tokens
    last_tool_use = session._last_tool_use

    for line in new_lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue

        ts = normalize_timestamp(entry.get("timestamp"), default=time.time())
        msg_type = entry.get("type", "")

        # Session metadata
        if not session.started_at:
            session.started_at = ts
        session.last_seen = ts

        # Model
        if entry.get("model"):
            session.model = entry["model"]

        # Tool use blocks — track what tool is being called
        content = entry.get("message", {}).get("content", [])
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    last_tool_use = block
                    session._last_tool_use = block
                    tool_name = block.get("name", "unknown")
                    inp = block.get("input", {})
                    desc = describe_tool_use(tool_name, inp)
                    if tool_name == "Bash":
                        session.bash_count += 1

        # Usage / token counting
        message_obj = entry.get("message", {})
        if not isinstance(message_obj, dict):
            message_obj = {}

        usage = message_obj.get("usage") or entry.get("usage")
        if usage and isinstance(usage, dict):
            raw_inp_tok = int(usage.get("input_tokens", 0) or 0)
            raw_out_tok = int(usage.get("output_tokens", 0) or 0)
            raw_cr_tok  = int(usage.get("cache_read_input_tokens", 0) or 0)
            raw_cw_tok  = int(usage.get("cache_creation_input_tokens", 0) or 0)

            inp_tok = raw_inp_tok
            out_tok = raw_out_tok
            cr_tok  = raw_cr_tok
            cw_tok  = raw_cw_tok

            message_id = message_obj.get("id")
            if message_id:
                prev = session._usage_by_message_id.get(message_id)
                if prev is not None:
                    # Same logical message may be logged repeatedly.
                    # Count only positive deltas beyond what we've seen.
                    inp_tok = max(0, raw_inp_tok - prev[0])
                    out_tok = max(0, raw_out_tok - prev[1])
                    cr_tok  = max(0, raw_cr_tok - prev[2])
                    cw_tok  = max(0, raw_cw_tok - prev[3])
                    session._usage_by_message_id[message_id] = (
                        max(prev[0], raw_inp_tok),
                        max(prev[1], raw_out_tok),
                        max(prev[2], raw_cr_tok),
                        max(prev[3], raw_cw_tok),
                    )
                else:
                    session._usage_by_message_id[message_id] = (
                        raw_inp_tok, raw_out_tok, raw_cr_tok, raw_cw_tok
                    )

            # Usage is per logical message, but some runtimes emit repeated
            # entries for the same message id. We account only the unseen delta.
            session.total_input  += inp_tok
            session.total_output += out_tok
            session.cache_read   += cr_tok
            session.cache_write  += cw_tok

            delta_tokens = inp_tok + out_tok
            delta_cost   = calc_cost({
                "input_tokens": inp_tok, "output_tokens": out_tok,
                "cache_read_input_tokens": cr_tok,
                "cache_creation_input_tokens": cw_tok,
            }, session.model)

            session.total_cost += delta_cost
            session.context_now = raw_inp_tok  # approximate

            # Attribute to last known tool
            if delta_tokens > 0 and last_tool_use:
                tool_name = last_tool_use.get("name", "unknown")
                inp_data  = last_tool_use.get("input", {})
                tkey = tool_key_for_name(tool_name)
                desc = describe_tool_use(tool_name, inp_data)

                session.tool_stats[tkey].tokens += delta_tokens
                session.tool_stats[tkey].cost   += delta_cost
                session.tool_stats[tkey].count  += 1

                session.operations.append(Operation(
                    ts=ts, tool=tkey, description=desc,
                    tokens=delta_tokens, cost=delta_cost,
                ))
                if len(session.operations) > 200:
                    session.operations = session.operations[-200:]

        # Detect compact — look for system messages with compaction markers
        role = entry.get("message", {}).get("role", "")
        if role == "user":
            content_raw = entry.get("message", {}).get("content", "")
            content_str = json.dumps(content_raw) if not isinstance(content_raw, str) else content_raw
            if "compact" in content_str.lower() or "compacted" in content_str.lower():
                before = prev_total
                after  = session.total_tokens
                if before > after + 1000:  # meaningful reduction
                    session.compact_events.append(CompactEvent(ts, before, after))
                    t = session.tool_stats["compact"]
                    t.tokens -= (before - after)
                    t.count  += 1

        prev_total = session.total_tokens

# ── JSONL watcher ──────────────────────────────────────────────────────────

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

# ── Hook HTTP server ───────────────────────────────────────────────────────

class HookHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # silence default logging

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            body   = self.rfile.read(length)
            event  = json.loads(body)
            STATE.add_hook_event(event)
            append_hook_server_log(
                "received "
                f"tool={event.get('tool_name', 'unknown') or 'unknown'} "
                f"session={event.get('session_id', 'unknown') or 'unknown'} "
                f"from={self.client_address[0]}"
            )

            # Enrich session with hook timing data
            session_id = event.get("session_id", "")
            tool_name  = event.get("tool_name", "")
            hook_type  = event.get("hook_type", "")

            if hook_type == "PostToolUse":
                # Trigger an immediate JSONL scan so token/cost updates do not
                # have to wait for the next periodic watcher tick.
                SCAN_NOW.set()

            if session_id and tool_name and hook_type == "PostToolUse":
                # find session across projects
                for proj in STATE.projects.values():
                    if session_id in proj.sessions:
                        s = proj.sessions[session_id]
                        duration = event.get("duration_ms", 0)
                        # Could enrich operations with exact timing here
                        break

            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
        except Exception as exc:
            append_hook_server_log(f"error type={type(exc).__name__}")
            self.send_response(400)
            self.end_headers()

    def do_GET(self):
        if self.path == "/state":
            snap = json.dumps(STATE.snapshot(), default=str).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(snap)
        else:
            self.send_response(404)
            self.end_headers()

def run_hook_server():
    server = HTTPServer(("127.0.0.1", HOOK_PORT), HookHandler)
    server.serve_forever()

# ── Entry point ────────────────────────────────────────────────────────────

def main():
    print(f"cc-monitor starting...")
    print(f"  JSONL dir : {CLAUDE_DIR}")
    print(f"  Hook port : {HOOK_PORT}")
    print(f"  State API : http://127.0.0.1:{HOOK_PORT}/state")

    t1 = threading.Thread(target=jsonl_watcher, daemon=True)
    t1.start()

    t2 = threading.Thread(target=run_hook_server, daemon=True)
    t2.start()

    print("Running. Press Ctrl+C to stop.\n")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopped.")

if __name__ == "__main__":
    main()
