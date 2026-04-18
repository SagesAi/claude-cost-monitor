"""JSONL log parsing utilities for cc-monitor."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .models import Session, ToolStats, CompactEvent, Operation
from .pricing import calc_cost
from .state import normalize_timestamp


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
