# cc-monitor

Real-time token usage and cost monitoring for Claude Code, aggregated by **project**.

[中文](README.zh.md)

## Features

- **Project-level aggregation** — monitor token usage and costs across multiple projects at once
- **Live TUI** — terminal dashboard powered by `rich`, refreshes every 2 seconds
- **Auto-scrolling operations** — recent tool calls cycle automatically so you never miss activity
- **Cost spike alerts** — detects sudden cost jumps (≥$0.50 in 5 min) and warns with a visual banner + terminal bell
- **Session-end summaries** — automatically logs finished sessions to `~/.claude/cc-monitor-sessions.jsonl` and prints a one-line summary to stderr
- **Dual data sources** — JSONL logs (accurate) + PostToolUse hooks (real-time sequence)
- **Cost estimation** — automatic pricing-based estimates for Sonnet / Opus / Haiku
- **Compact detection** — identifies context compaction events and shows tokens saved
- **Non-intrusive** — uses Claude Code's official hook mechanism, no modifications to Claude Code itself

## Architecture

```
~/.claude/projects/          JSONL logs (exact token counts)
        │
        ▼
  cc_monitor.monitor ──────── HTTP :7723/state
  (daemon)          ▲
        │           │
  hook events    cc_monitor.tui
  (PostToolUse)  (terminal UI)
```

- **src/cc_monitor/** — modular Python package
  - `monitor.py` — orchestrates watcher + server threads
  - `watcher.py` — tails JSONL files and aggregates data
  - `server.py` — HTTP hook server (`/state` endpoint)
  - `tui.py` — terminal UI that fetches state and renders it
  - `models.py` — `Session`, `Project`, `ToolStats`, etc.
  - `pricing.py` — model pricing tables and cost estimation
  - `parser.py` — JSONL parsing and tool description helpers
- **post_tool_use.sh** — Claude Code PostToolUse hook script (copied to `~/.claude/` during install)

## Installation

### Requirements

- Python >= 3.10
- [rich](https://github.com/Textualize/rich) >= 13.0 (for TUI rendering)

### Quick start

```bash
# 1. Clone the repository
git clone ... cc-monitor
cd cc-monitor

# 2. Install in development mode
python -m pip install -e .

# 3. Install the hook
#    - copies the script to ~/.claude/cc-monitor-post_tool_use.sh
#    - merges PostToolUse config into ~/.claude/settings.json
cc-monitor-install

# 4. Start the monitor daemon (background)
cc-monitor &

# 5. Start the TUI (in a new terminal)
cc-monitor-tui
```

If you prefer not to install into your environment, you can also run directly:

```bash
python -m cc_monitor          # start daemon
python -m cc_monitor.tui      # start TUI
```

If you want to configure the hook manually, see [settings.json.template](/settings.json.template).

### Uninstall

```bash
# 1. Uninstall the package
python -m pip uninstall cc-monitor

# 2. Remove the hook script and the PostToolUse entry from settings.json
rm ~/.claude/cc-monitor-post_tool_use.sh
```

Then manually edit `~/.claude/settings.json` and remove the `hooks.PostToolUse` entry pointing to `cc-monitor-post_tool_use.sh`.

## Commands

After installation, three commands are available:

- `cc-monitor-install` — install the hook into `~/.claude/`
- `cc-monitor` — start the background monitor
- `cc-monitor-tui` — start the terminal UI

The installer also supports:

- `cc-monitor-install --help`
- `cc-monitor-install --dry-run`
- `cc-monitor-install --claude-dir /path/to/.claude`

## UI Overview

```
┌─────────────────────────────────────────────────────────────────┐
│ cc-monitor  ● hook  ● jsonl  refreshed 14:38:42  total: $7.72   │
├─────────────────────────────────────────────────────────────────┤
│ ⚠ my-startup +$0.82                                            │
├───────────────────┬─────────────────────────────────────────────┤
│ PROJECTS          │  my-startup                                  │
│                   │  ┌──────────────────────────────────────┐   │
│ ● my-startup $4.21│  │ 1.24M tokens  $4.21  12 sessions  8× │   │
│   api-gateway$1.87│  ├──────────────────────────────────────┤   │
│   data-pipeli$0.94│  │ current session  #a3f2               │   │
│   infra-scrip$0.52│  │ ┌────────┐ ┌────────┐ ┌──────────┐ │   │
│   docs-site  $0.18│  │ │ 134k   │ │ $0.43  │ │ 2.1k     │ │   │
│                   │  │ │input   │ │session │ │cache hit │ │   │
│                   │  │ │tokens  │ │cost    │ │tokens    │ │   │
│                   │  │ └────────┘ └────────┘ └──────────┘ │   │
│                   │  ├──────────────────────────────────────┤   │
│                   │  │ bash      ████████████  769k  $2.18  │   │
│                   │  │ file_read ████░░░░░░░░  298k  $0.95  │   │
│                   │  │ compact   ───────────  -842k  saved  │   │
│                   │  ├──────────────────────────────────────┤   │
│                   │  │ #a3f2 ● 14:21  134k  $0.43  1× bash41│   │
│                   │  │ #9d1b   10:05  312k  $0.98  3× bash89│   │
│                   │  ├──────────────────────────────────────┤   │
│                   │  │ 14:38  bash      pytest tests/  +2.3k│   │
│                   │  │ 14:37  bash      find . -name   +8.9k│   │
│                   │  │ 14:32  compact   230k → 134k    -96k │   │
└───────────────────┴─────────────────────────────────────────────┘
│ ↑↓ select project  ·  q quit  ·  refreshes every 2s            │
└─────────────────────────────────────────────────────────────────┘
```

## Session-end Summary

When a Claude Code session ends (no JSONL activity for 5 minutes), `cc-monitor` automatically:

1. Appends a summary record to `~/.claude/cc-monitor-sessions.jsonl`
2. Prints a one-line summary to stderr:
   ```
   cc-monitor: session ended  #a3f2d1e9  2.0k tokens  $0.43  (compaction saved 96k tokens)
   ```

You can later query this file for historical analysis:
```bash
cat ~/.claude/cc-monitor-sessions.jsonl | jq -s 'group_by(.project)[] | {project: .[0].project, sessions: length, total_cost: map(.total_cost) | add}'

## Development

```bash
# Install development dependencies
python -m pip install -e ".[dev]"

# Run tests
pytest

# Run specific test modules
pytest tests/test_parser.py
pytest tests/test_state.py
pytest tests/test_tui.py
```

## Data Sources

| Metric | Source | Accuracy |
|--------|--------|----------|
| Token counts | JSONL tail | Exact (official count) |
| Operation attribution | JSONL tool_use blocks | High |
| Operation timing | Hook PostToolUse | Real-time |
| Compact detection | JSONL system message | High |
| Cost | Pricing-based estimate | ~99% |

## Troubleshooting

### TUI shows "Cannot connect to cc-monitor daemon"

- Make sure the monitor is running: `cc-monitor &` or `python -m cc_monitor`
- Check if port 7723 is in use: `lsof -i :7723`
- Check the monitor logs for errors

### Hook is installed but the operation list isn't updating in real time

- Some Claude Code versions may miss hook triggers. Token counts and costs remain accurate via JSONL; only the live operation timeline may be slightly delayed.
- Verify that `~/.claude/settings.json` has `hooks.PostToolUse` pointing to `cc-monitor-post_tool_use.sh`.
- Ensure the script is executable: `chmod +x ~/.claude/cc-monitor-post_tool_use.sh`

### Project names look wrong

`cc-monitor` automatically parses Claude Code's encoded path prefixes. If a project name appears truncated or contains too many path segments, check the directory names under `~/.claude/projects/`.

## Known Limitations

- Hooks may occasionally misfire on some Claude Code versions, but JSONL data remains accurate
- Context window usage is approximated via `input_tokens`, not an exact measurement
- Compact detection relies on JSONL message content and may very rarely miss an event
