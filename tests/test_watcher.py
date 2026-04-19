from cc_monitor.parser import parse_jsonl_file
from cc_monitor.watcher import scan_projects, _run_one_watcher_cycle
import cc_monitor.config as config
import cc_monitor.globals as globals_module


class TestWatcherErrorLogging:
    def test_exception_logged_to_stderr(self, capsys):
        original_scan = scan_projects

        def bad_scan():
            raise RuntimeError("disk read error")

        import cc_monitor.watcher as watcher_module
        watcher_module.scan_projects = bad_scan
        try:
            _run_one_watcher_cycle()
        finally:
            watcher_module.scan_projects = original_scan

        captured = capsys.readouterr()
        assert "disk read error" in captured.err or "disk read error" in captured.out


class TestScanProjects:
    def test_includes_subagent_jsonl(self, tmp_path, monkeypatch):
        from cc_monitor.globals import STATE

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

        monkeypatch.setattr(config, "CLAUDE_DIR", tmp_path)

        import cc_monitor.watcher as watcher_module
        monkeypatch.setattr(watcher_module, "CLAUDE_DIR", tmp_path)

        state = globals_module.State()
        monkeypatch.setattr(globals_module, "STATE", state)
        monkeypatch.setattr(watcher_module, "STATE", state)

        called = []
        original_parse = parse_jsonl_file

        def fake_parse(filepath, session):
            called.append(filepath)

        monkeypatch.setattr(watcher_module, "parse_jsonl_file", fake_parse)
        try:
            watcher_module.scan_projects()
        finally:
            monkeypatch.setattr(watcher_module, "parse_jsonl_file", original_parse)

        assert main_jsonl in called
        assert sub_jsonl in called


class TestSessionEndLogging:
    def test_logs_ended_session_to_stderr(self, tmp_path, monkeypatch, capsys):
        import cc_monitor.watcher as watcher_module
        from cc_monitor.globals import STATE
        from cc_monitor.models import Session

        monkeypatch.setattr(watcher_module, "SESSION_LOG", tmp_path / "sessions.jsonl")

        state = STATE.__class__()
        proj = state.get_or_create_project("proj", "proj")
        s = Session("sid", "/proj")
        s.active = True
        s.total_cost = 1.5
        s.total_input = 1500
        s.total_output = 500
        proj.sessions[s.session_id] = s

        monkeypatch.setattr(watcher_module, "STATE", state)

        # first cycle establishes active set
        watcher_module._run_one_watcher_cycle()

        # simulate session going inactive by making scan_projects a no-op
        # and manually marking inactive
        s.active = False
        watcher_module._run_one_watcher_cycle()

        captured = capsys.readouterr()
        assert "session ended" in captured.err
        assert "2.0k tokens" in captured.err
        assert "$1.50" in captured.err

        # verify log file written
        log_file = tmp_path / "sessions.jsonl"
        assert log_file.exists()
        lines = log_file.read_text().strip().split("\n")
        assert len(lines) == 1
        import json
        record = json.loads(lines[0])
        assert record["session_id"] == "sid"
        assert record["total_cost"] == 1.5
