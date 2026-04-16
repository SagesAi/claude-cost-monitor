"""Tests for cc-monitor fixes."""
import json
import tempfile
from pathlib import Path
import time
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent))

from monitor import Session, parse_jsonl_file, State, derive_project_name


# ── helpers ────────────────────────────────────────────────────────────────

def make_jsonl(entries: list[dict]) -> Path:
    """Write a list of dicts as JSONL to a temp file; return its Path."""
    tmp = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False, mode="w")
    for e in entries:
        tmp.write(json.dumps(e) + "\n")
    tmp.close()
    return Path(tmp.name)


def make_usage_entry(input_tokens, output_tokens, cache_read=0, cache_write=0,
                     model="claude-sonnet-4", ts=None, msg_id=None):
    return {
        "timestamp": ts or time.time(),
        "type": "assistant",
        "model": model,
        "message": {
            **({"id": msg_id} if msg_id else {}),
            "role": "assistant",
            "content": [],
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": cache_write,
            },
        },
    }


# ── Fix #1: token accumulation ─────────────────────────────────────────────

class TestTokenAccumulation:
    """Each JSONL entry contains per-message usage, so tokens must be summed."""

    def test_two_messages_sum_correctly(self):
        """Two sequential messages: total should be the sum, not the max."""
        entries = [
            make_usage_entry(input_tokens=1000, output_tokens=100),
            make_usage_entry(input_tokens=500,  output_tokens=50),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input  == 1500, f"expected 1500, got {s.total_input}"
        assert s.total_output == 150,  f"expected 150, got {s.total_output}"

    def test_smaller_message_after_larger_is_not_dropped(self):
        """A message with fewer tokens than previous must not be silently skipped."""
        entries = [
            make_usage_entry(input_tokens=50_000, output_tokens=500),
            make_usage_entry(input_tokens=30_000, output_tokens=300),  # smaller — was dropped before
            make_usage_entry(input_tokens=60_000, output_tokens=600),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input  == 140_000, f"expected 140000, got {s.total_input}"
        assert s.total_output == 1_400,   f"expected 1400, got {s.total_output}"

    def test_cost_calculated_from_all_messages(self):
        """Cost should reflect every message, not just the monotonic-max delta."""
        entries = [
            make_usage_entry(input_tokens=1_000_000, output_tokens=0),
            make_usage_entry(input_tokens=1_000_000, output_tokens=0),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        # Sonnet: $3/M input. 2M tokens = $6.00
        assert abs(s.total_cost - 6.0) < 0.01, f"expected $6.00, got ${s.total_cost}"

    def test_cache_tokens_summed(self):
        entries = [
            make_usage_entry(input_tokens=100, output_tokens=10, cache_read=5000, cache_write=1000),
            make_usage_entry(input_tokens=100, output_tokens=10, cache_read=3000, cache_write=500),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.cache_read  == 8000, f"expected 8000, got {s.cache_read}"
        assert s.cache_write == 1500, f"expected 1500, got {s.cache_write}"

    def test_duplicate_entries_same_message_id_count_once(self):
        """Repeated usage lines for the same message id must not be double-counted."""
        entries = [
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=5000, msg_id="m1"),
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=5000, msg_id="m1"),
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=5000, msg_id="m1"),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input == 1000, f"expected 1000, got {s.total_input}"
        assert s.total_output == 100, f"expected 100, got {s.total_output}"
        assert s.cache_read == 5000, f"expected 5000, got {s.cache_read}"

    def test_same_message_id_with_increasing_usage_counts_delta(self):
        """If same message id is re-emitted with larger usage, count only the increment."""
        entries = [
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=1000, msg_id="m1"),
            make_usage_entry(input_tokens=1300, output_tokens=150, cache_read=1200, msg_id="m1"),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input == 1300, f"expected 1300, got {s.total_input}"
        assert s.total_output == 150, f"expected 150, got {s.total_output}"
        assert s.cache_read == 1200, f"expected 1200, got {s.cache_read}"

    def test_tool_attribution_survives_incremental_reads(self):
        """Usage emitted in a later watcher cycle should still be attributed."""
        entries = [
            {
                "timestamp": time.time(),
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Edit",
                            "input": {"file_path": "/tmp/demo.txt"},
                        }
                    ],
                },
            },
            make_usage_entry(input_tokens=1200, output_tokens=300, msg_id="m1"),
        ]
        f = make_jsonl(entries[:1])
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entries[1]) + "\n")

        parse_jsonl_file(f, s)

        assert "file_write" in s.tool_stats
        assert s.tool_stats["file_write"].tokens == 1500
        assert s.tool_stats["file_write"].count == 1

    def test_grep_operation_keeps_pattern_and_path(self):
        entries = [
            {
                "timestamp": time.time(),
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Grep",
                            "input": {"pattern": "foo_bar", "path": "/tmp/src"},
                        }
                    ],
                },
            },
            make_usage_entry(input_tokens=900, output_tokens=100, msg_id="m2"),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert "grep" in s.tool_stats
        assert s.operations[-1].tool == "grep"
        assert s.operations[-1].description == "foo_bar @ /tmp/src"


# ── Fix #3: data race ──────────────────────────────────────────────────────

class TestDataRace:
    """scan_projects must hold the lock during parse_jsonl_file calls."""

    def test_snapshot_returns_consistent_token_count(self):
        """State.snapshot() called concurrently with parsing should not see partial updates."""
        import threading
        import monitor as m

        state = m.State()
        entries = [make_usage_entry(input_tokens=1000, output_tokens=100)] * 50
        f = make_jsonl(entries)

        session = state.get_or_create_session("proj", "name", f.stem)
        results = []

        def parse():
            parse_jsonl_file(f, session)

        def snap():
            for _ in range(20):
                results.append(state.snapshot())
                time.sleep(0.001)

        t1 = threading.Thread(target=parse)
        t2 = threading.Thread(target=snap)
        t1.start(); t2.start()
        t1.join(); t2.join()

        # Should not raise; all snapshots should have consistent non-negative costs
        for snap_data in results:
            total = snap_data["total_cost_all_time"]
            assert total >= 0

    def test_scan_projects_includes_subagent_jsonl(self, tmp_path, monkeypatch):
        """scan_projects should parse both root and subagents/*.jsonl files."""
        import monitor as m

        # project/
        #   main-session.jsonl
        #   main-session/subagents/agent-xxx.jsonl
        proj_dir = tmp_path / "-home-user-myproj"
        proj_dir.mkdir(parents=True, exist_ok=True)
        main_jsonl = proj_dir / "main-session.jsonl"
        main_jsonl.write_text("", encoding="utf-8")

        subagent_dir = proj_dir / "main-session" / "subagents"
        subagent_dir.mkdir(parents=True, exist_ok=True)
        sub_jsonl = subagent_dir / "agent-abc.jsonl"
        sub_jsonl.write_text("", encoding="utf-8")

        monkeypatch.setattr(m, "CLAUDE_DIR", tmp_path)
        monkeypatch.setattr(m, "STATE", m.State())

        called = []
        original_parse = m.parse_jsonl_file

        def fake_parse(filepath, session):
            called.append(Path(filepath))

        monkeypatch.setattr(m, "parse_jsonl_file", fake_parse)
        try:
            m.scan_projects()
        finally:
            monkeypatch.setattr(m, "parse_jsonl_file", original_parse)

        assert main_jsonl in called
        assert sub_jsonl in called


# ── Fix #4: watcher error logging ─────────────────────────────────────────

class TestWatcherErrorLogging:
    """jsonl_watcher must not silently swallow exceptions."""

    def test_exception_logged_to_stderr(self, capsys):
        """If scan_projects raises, the error must appear on stderr."""
        import monitor as m
        import threading

        original_scan = m.scan_projects
        call_count = [0]

        def bad_scan():
            call_count[0] += 1
            if call_count[0] == 1:
                raise RuntimeError("disk read error")

        m.scan_projects = bad_scan

        # Run one iteration of the watcher manually
        try:
            m._run_one_watcher_cycle()
        except Exception:
            pass
        finally:
            m.scan_projects = original_scan

        captured = capsys.readouterr()
        assert "disk read error" in captured.err or "disk read error" in captured.out


# ── Fix #5: jsonl_ok / hook_ok status ─────────────────────────────────────

class TestStatusIndicators:
    """hook_ok and jsonl_ok must reflect actual state."""

    def test_jsonl_ok_false_when_claude_dir_missing(self, tmp_path, monkeypatch):
        import monitor as m
        monkeypatch.setattr(m, "CLAUDE_DIR", tmp_path / "nonexistent")

        snap = m.STATE.snapshot()
        assert snap["jsonl_ok"] is False

    def test_jsonl_ok_true_when_claude_dir_exists(self, tmp_path, monkeypatch):
        import monitor as m
        monkeypatch.setattr(m, "CLAUDE_DIR", tmp_path)

        snap = m.STATE.snapshot()
        assert snap["jsonl_ok"] is True

    def test_hook_ok_false_initially(self, monkeypatch):
        import monitor as m
        state = m.State()
        snap = state.snapshot()
        assert snap["hook_ok"] is False

    def test_hook_ok_true_after_recent_hook_event(self, monkeypatch):
        import monitor as m
        state = m.State()
        state.add_hook_event({"hook_type": "PostToolUse", "timestamp": time.time()})
        snap = state.snapshot()
        assert snap["hook_ok"] is True

    def test_hook_ok_true_with_string_timestamp(self):
        import monitor as m
        state = m.State()
        state.add_hook_event({"hook_type": "PostToolUse", "timestamp": str(time.time())})
        snap = state.snapshot()
        assert snap["hook_ok"] is True

    def test_hook_ok_true_with_iso_timestamp(self):
        import monitor as m
        state = m.State()
        state.add_hook_event({
            "hook_type": "PostToolUse",
            "timestamp": datetime.now().isoformat(),
        })
        snap = state.snapshot()
        assert snap["hook_ok"] is True


class TestTimestampRobustness:
    """Mixed timestamp formats should never crash snapshot sorting."""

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


# ── Fix #8: field rename ───────────────────────────────────────────────────

class TestFieldRename:
    """total_cost_today must be renamed to total_cost_all_time."""

    def test_snapshot_has_total_cost_all_time(self):
        import monitor as m
        snap = m.STATE.snapshot()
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


# ── Fix: derive_project_name ───────────────────────────────────────────────

class TestDeriveProjectName:
    """derive_project_name strips the leading '-' and drops the home/<user> prefix."""

    def test_simple_project(self):
        # -home-user-code-myapp → 'code-myapp' (everything after home/username)
        assert derive_project_name("-home-user-code-myapp") == "code-myapp"

    def test_hyphenated_project_name(self):
        # -home-user-my-cool-project → 'my-cool-project' (everything after home/username)
        result = derive_project_name("-home-user-my-cool-project")
        assert result == "my-cool-project"

    def test_deep_path(self):
        # -home-user-dev-work-project-foo → 'dev-work-project-foo'
        result = derive_project_name("-home-user-dev-work-project-foo")
        assert result == "dev-work-project-foo"

    def test_macos_users_prefix(self):
        # -Users-zhouyibo-dev-claude_code_cost → 'dev-claude_code_cost'
        result = derive_project_name("-Users-zhouyibo-dev-claude_code_cost")
        assert result == "dev-claude_code_cost"

    def test_no_leading_dash(self):
        # Not a Claude-encoded path — return as-is
        assert derive_project_name("myproject") == "myproject"
