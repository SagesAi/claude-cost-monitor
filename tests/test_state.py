import time
from datetime import datetime

from cc_monitor.models import Session
from cc_monitor.state import State, normalize_timestamp


class TestNormalizeTimestamp:
    def test_none_returns_default(self):
        assert normalize_timestamp(None, default=42) == 42

    def test_float_passthrough(self):
        assert normalize_timestamp(1700000000.0) == 1700000000.0

    def test_string_number(self):
        assert normalize_timestamp("1700000000") == 1700000000.0

    def test_iso_string(self):
        ts = normalize_timestamp("2024-01-01T00:00:00+00:00")
        assert ts is not None
        assert ts > 0

    def test_millisecond_epoch(self):
        assert normalize_timestamp(1700000000000) == 1700000000.0

    def test_invalid_returns_default(self):
        assert normalize_timestamp("not-a-timestamp", default=0) == 0


class TestSnapshot:
    def test_snapshot_has_total_cost_all_time(self):
        state = State()
        snap = state.snapshot()
        assert "total_cost_all_time" in snap
        assert "total_cost_today" not in snap

    def test_snapshot_has_billable_tokens(self):
        state = State()
        proj = state.get_or_create_project("proj", "proj")
        s = Session("sid", "/proj")
        s.total_input = 100
        s.total_output = 20
        s.cache_read = 300
        s.cache_write = 40
        proj.sessions[s.session_id] = s

        snap = state.snapshot()
        p = snap["projects"][0]
        assert p["total_tokens"] == 120
        assert p["billable_tokens"] == 460

    def test_snapshot_exposes_latest_input_tokens(self):
        state = State()
        proj = state.get_or_create_project("proj", "proj")
        s = Session("sid", "/proj")
        s.context_now = 1234
        proj.sessions[s.session_id] = s

        snap = state.snapshot()
        p = snap["projects"][0]
        assert p["sessions"][0]["latest_input_tokens"] == 1234

    def test_snapshot_sorts_sessions_with_mixed_last_seen_types(self):
        state = State()
        proj = state.get_or_create_project("proj", "proj")

        s_old = Session("old11111", "/proj")
        s_old.last_seen = "1700000000"
        proj.sessions[s_old.session_id] = s_old

        s_new = Session("new22222", "/proj")
        s_new.last_seen = 1800000000.0
        proj.sessions[s_new.session_id] = s_new

        s_bad = Session("bad33333", "/proj")
        s_bad.last_seen = "not-a-timestamp"
        proj.sessions[s_bad.session_id] = s_bad

        snap = state.snapshot()
        sessions = snap["projects"][0]["sessions"]
        assert [s["id"] for s in sessions] == ["new22222", "old11111", "bad33333"]


class TestStatusIndicators:
    def test_jsonl_ok_false_when_claude_dir_missing(self):
        state = State()
        snap = state.snapshot(claude_dir_exists=False)
        assert snap["jsonl_ok"] is False

    def test_jsonl_ok_true_when_claude_dir_exists(self):
        state = State()
        snap = state.snapshot(claude_dir_exists=True)
        assert snap["jsonl_ok"] is True

    def test_hook_ok_false_initially(self):
        state = State()
        snap = state.snapshot()
        assert snap["hook_ok"] is False

    def test_hook_ok_true_after_recent_hook_event(self):
        state = State()
        state.add_hook_event({"hook_type": "PostToolUse", "timestamp": time.time()})
        snap = state.snapshot()
        assert snap["hook_ok"] is True

    def test_hook_ok_true_with_string_timestamp(self):
        state = State()
        state.add_hook_event({"hook_type": "PostToolUse", "timestamp": str(time.time())})
        snap = state.snapshot()
        assert snap["hook_ok"] is True

    def test_hook_ok_true_with_iso_timestamp(self):
        state = State()
        state.add_hook_event({
            "hook_type": "PostToolUse",
            "timestamp": datetime.now().isoformat(),
        })
        snap = state.snapshot()
        assert snap["hook_ok"] is True
