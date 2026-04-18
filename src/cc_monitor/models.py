"""Data models for cc-monitor."""

from __future__ import annotations

from collections import defaultdict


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
