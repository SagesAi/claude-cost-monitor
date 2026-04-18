import json
from pathlib import Path

from cc_monitor.installer import run_install, HOOK_FILENAME


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_run_install_creates_hook_and_settings(tmp_path, monkeypatch):
    claude_dir = tmp_path / ".claude"
    monkeypatch.setenv("CC_MONITOR_CLAUDE_DIR", str(claude_dir))

    rc = run_install()
    assert rc == 0

    script = claude_dir / HOOK_FILENAME
    settings_path = claude_dir / "settings.json"
    assert script.exists()
    assert settings_path.exists()

    settings = _load_json(settings_path)
    rule = settings["hooks"]["PostToolUse"][0]
    cmd = rule["hooks"][0]["command"]
    assert cmd == f"bash {script}"


def test_run_install_is_idempotent_no_duplicate_rule(tmp_path, monkeypatch):
    claude_dir = tmp_path / ".claude"
    monkeypatch.setenv("CC_MONITOR_CLAUDE_DIR", str(claude_dir))

    assert run_install() == 0
    assert run_install() == 0

    settings = _load_json(claude_dir / "settings.json")
    rules = settings["hooks"]["PostToolUse"]
    commands = [
        hook["command"]
        for rule in rules
        for hook in rule.get("hooks", [])
        if hook.get("type") == "command"
    ]
    assert commands.count(f"bash {claude_dir / HOOK_FILENAME}") == 1


def test_main_supports_dry_run_without_writing(tmp_path, capsys):
    claude_dir = tmp_path / ".claude"

    from cc_monitor.installer import main
    rc = main(["--dry-run", "--claude-dir", str(claude_dir)])
    assert rc == 0
    assert not claude_dir.exists()

    captured = capsys.readouterr()
    assert "dry-run" in captured.out
    assert "would create" in captured.out
