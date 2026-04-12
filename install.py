#!/usr/bin/env python3
"""
Install cc-monitor hook into Claude Code global settings.

What this script does:
1) Copy post_tool_use.sh to ~/.claude/cc-monitor-post_tool_use.sh
2) Merge PostToolUse hook config into ~/.claude/settings.json
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path

HOOK_FILENAME = "cc-monitor-post_tool_use.sh"


def get_claude_dir() -> Path:
    override = os.environ.get("CC_MONITOR_CLAUDE_DIR")
    return Path(override).expanduser() if override else Path.home() / ".claude"


def build_post_tool_use_rule(command: str) -> dict:
    return {
        "matcher": ".*",
        "hooks": [
            {
                "type": "command",
                "command": command,
            }
        ],
    }


def has_command_rule(post_tool_use_rules: list, command: str) -> bool:
    for rule in post_tool_use_rules:
        if not isinstance(rule, dict):
            continue
        for hook in rule.get("hooks", []):
            if not isinstance(hook, dict):
                continue
            if hook.get("type") == "command" and hook.get("command") == command:
                return True
    return False


def ensure_post_tool_use_hook(settings: dict, command: str) -> bool:
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("'hooks' in settings.json must be an object")

    post = hooks.setdefault("PostToolUse", [])
    if not isinstance(post, list):
        raise ValueError("'hooks.PostToolUse' in settings.json must be a list")

    if has_command_rule(post, command):
        return False

    post.append(build_post_tool_use_rule(command))
    return True


def load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} root must be a JSON object")
    return data


def backup_file(path: Path) -> Path:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak.{ts}")
    shutil.copy2(path, backup)
    return backup


def write_settings(path: Path, settings: dict):
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def install_hook_script(src: Path, dst: Path):
    shutil.copy2(src, dst)
    mode = dst.stat().st_mode
    dst.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def run_install() -> int:
    repo_root = Path(__file__).resolve().parent
    src_script = repo_root / "post_tool_use.sh"
    if not src_script.exists():
        print(f"ERROR: missing hook script: {src_script}", file=sys.stderr)
        return 1

    claude_dir = get_claude_dir()
    claude_dir.mkdir(parents=True, exist_ok=True)

    dst_script = claude_dir / HOOK_FILENAME
    install_hook_script(src_script, dst_script)

    settings_path = claude_dir / "settings.json"
    try:
        settings = load_settings(settings_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    command = f"bash {dst_script}"
    changed = ensure_post_tool_use_hook(settings, command)

    backup = None
    if changed:
        if settings_path.exists():
            backup = backup_file(settings_path)
        write_settings(settings_path, settings)

    print("cc-monitor install complete.")
    print(f"  Claude dir : {claude_dir}")
    print(f"  Hook script: {dst_script}")
    if changed:
        print(f"  settings   : {settings_path} (updated)")
        if backup:
            print(f"  backup     : {backup}")
    else:
        print(f"  settings   : {settings_path} (already configured)")
    return 0


def main() -> int:
    return run_install()


if __name__ == "__main__":
    raise SystemExit(main())
