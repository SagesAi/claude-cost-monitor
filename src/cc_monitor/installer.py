#!/usr/bin/env python3
"""
Install cc-monitor hook into Claude Code global settings.

What this script does:
1) Copy post_tool_use.sh to ~/.claude/cc-monitor-post_tool_use.sh
2) Merge PostToolUse hook config into ~/.claude/settings.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path

HOOK_FILENAME = "cc-monitor-post_tool_use.sh"


def get_claude_dir(override: str | Path | None = None) -> Path:
    if override is not None:
        return Path(override).expanduser()
    env_override = os.environ.get("CC_MONITOR_CLAUDE_DIR")
    return Path(env_override).expanduser() if env_override else Path.home() / ".claude"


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cc-monitor-install",
        description="Install cc-monitor hook into Claude Code settings.",
    )
    parser.add_argument(
        "--claude-dir",
        default=None,
        help="Target Claude config directory. Defaults to $CC_MONITOR_CLAUDE_DIR or ~/.claude.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would change without writing files.",
    )
    return parser


def run_install(claude_dir_override: str | Path | None = None, dry_run: bool = False) -> int:
    repo_root = Path(__file__).resolve().parent
    src_script = repo_root / "post_tool_use.sh"
    # When installed as a package (src layout), the hook script lives in the
    # repository root, two levels above this module.
    if not src_script.exists():
        candidate = repo_root.parent.parent
        if (candidate / "post_tool_use.sh").exists():
            src_script = candidate / "post_tool_use.sh"
        else:
            print(f"ERROR: missing hook script: {src_script}", file=sys.stderr)
            return 1

    claude_dir = get_claude_dir(claude_dir_override)
    if not dry_run:
        claude_dir.mkdir(parents=True, exist_ok=True)

    dst_script = claude_dir / HOOK_FILENAME
    if not dry_run:
        install_hook_script(src_script, dst_script)

    settings_path = claude_dir / "settings.json"
    try:
        settings = load_settings(settings_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    command = f"bash {dst_script}"
    changed = ensure_post_tool_use_hook(settings, command)
    settings_existed = settings_path.exists()

    backup = None
    if changed and not dry_run:
        if settings_existed:
            backup = backup_file(settings_path)
        write_settings(settings_path, settings)

    print("cc-monitor install dry-run." if dry_run else "cc-monitor install complete.")
    print(f"  Claude dir : {claude_dir}")
    print(f"  Hook script: {dst_script}")
    if changed:
        if dry_run:
            action = "would update" if settings_existed else "would create"
        else:
            action = "updated"
        print(f"  settings   : {settings_path} ({action})")
        if backup:
            print(f"  backup     : {backup}")
    else:
        print(f"  settings   : {settings_path} (already configured)")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_install(claude_dir_override=args.claude_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
