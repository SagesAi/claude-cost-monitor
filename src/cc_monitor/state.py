"""Central state store for cc-monitor."""

from __future__ import annotations

import time
import threading
from datetime import datetime

from .models import Project, Session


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

    def snapshot(self, claude_dir_exists: bool = True) -> dict:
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
                "jsonl_ok":     claude_dir_exists,
                "updated_at":   time.time(),
            }
