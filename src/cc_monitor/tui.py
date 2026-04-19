#!/usr/bin/env python3
"""
cc-monitor TUI — terminal dashboard for Claude Code token monitoring.
Fetches state from monitor.py's HTTP API and renders with rich.
"""

import sys
import os
import tty
import termios
import select
import time
import json
import threading
import queue
import urllib.request
import urllib.error
from datetime import datetime

try:
    from rich.console import Console, Group
    from rich.table import Table
    from rich.panel import Panel
    from rich.columns import Columns
    from rich.text import Text
    from rich.live import Live
    from rich import box
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

API_URL  = "http://127.0.0.1:7723/state"
REFRESH  = 2.0
UI_TICK  = 0.05
API_TIMEOUT = 1.0

console = Console() if HAS_RICH else None
APP_BG = "#111418"
PANEL_BORDER = "#2a2f3a"
MUTED = "#8b93a7"
TEXT = "#d7dce5"
GREEN = "#57d364"
CYAN = "#5cc8ff"
MAGENTA = "#d38bff"
YELLOW = "#f0b84b"
RED = "#ff6b6b"
SELECTED_BORDER = "#3b82f6"
ACTIVE_BORDER = "#2fbf5b"

# ── helpers ────────────────────────────────────────────────────────────────

def fmt_tokens(n: int) -> str:
    if n < 0:
        return f"-{fmt_tokens(-n)}"
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}k"
    return str(n)

def fmt_cost(c: float) -> str:
    return f"${c:.2f}" if c >= 0.01 else f"${c:.4f}"

def fmt_time(ts) -> str:
    if not ts:
        return "—"
    try:
        dt = datetime.fromtimestamp(float(ts))
        now = datetime.now()
        if dt.date() == now.date():
            return dt.strftime("%H:%M:%S")
        return dt.strftime("%m/%d %H:%M")
    except Exception:
        return "—"

def fmt_session_time(ts) -> str:
    if not ts:
        return "—"
    try:
        dt = datetime.fromtimestamp(float(ts))
        now = datetime.now()
        if dt.date() == now.date():
            return f"today {dt.strftime('%H:%M')}"
        if (now.date() - dt.date()).days == 1:
            return f"yesterday {dt.strftime('%H:%M')}"
        return dt.strftime("%m/%d %H:%M")
    except Exception:
        return "—"

def bar(used: int, total: int, width: int = 20) -> Text:
    pct  = min(used / max(total, 1), 1.0)
    fill = int(pct * width)
    rest = width - fill
    color = "green" if pct < 0.6 else "yellow" if pct < 0.8 else "red"
    t = Text()
    t.append("█" * fill, style=color)
    t.append("░" * rest, style="bright_black")
    return t

def fetch_state(timeout: float = API_TIMEOUT) -> dict | None:
    try:
        with urllib.request.urlopen(API_URL, timeout=timeout) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


def _poll_state(state_queue: queue.Queue, stop_event: threading.Event):
    """Background thread: fetch state periodically without blocking input/UI."""
    while not stop_event.is_set():
        new_state = fetch_state()
        try:
            while True:
                state_queue.get_nowait()
        except queue.Empty:
            pass
        state_queue.put(new_state)
        if stop_event.wait(REFRESH):
            return


def _extract_keys_from_buffer(buf: str) -> tuple[list[str], str]:
    """Parse raw terminal input stream into logical keys."""
    keys: list[str] = []
    i = 0
    n = len(buf)

    while i < n:
        ch = buf[i]

        if ch in ("q", "Q", "\x03"):  # q, Q, Ctrl+C
            keys.append("quit")
            i += 1
            continue

        if ch != "\x1b":
            i += 1
            continue

        # Need at least ESC + prefix + code (e.g. ESC [ A)
        if i + 1 >= n:
            break
        prefix = buf[i + 1]
        if prefix not in ("[", "O"):  # unsupported escape sequence
            i += 1
            continue
        if i + 2 >= n:
            break

        code = buf[i + 2]
        if code == "A":
            keys.append("up")
        elif code == "B":
            keys.append("down")
        i += 3

    return keys, buf[i:]

# ── render sections ────────────────────────────────────────────────────────

def metric_card(value: str, label: str, value_style: str) -> Panel:
    body = Text()
    body.append(value + "\n", style=f"bold {value_style}")
    body.append(label, style=MUTED)
    return Panel(body, border_style=PANEL_BORDER, padding=(1, 2))


def split_sessions_for_display(sessions: list[dict]) -> tuple[dict | None, list[dict]]:
    if not sessions:
        return None, []
    primary = next((s for s in sessions if s.get("active")), sessions[0])
    collapsed = [s for s in sessions if s is not primary]
    return primary, collapsed


def render_project_list(projects: list, selected: int) -> Group:
    rows = []
    for i, p in enumerate(projects):
        grid = Table.grid(expand=True)
        grid.add_column(ratio=4)
        grid.add_column(ratio=1, justify="right")

        name_style = CYAN if i == selected else TEXT
        left = Text()
        left.append("● " if p.get("has_active") else "  ",
                    style=GREEN if p.get("has_active") else MUTED)
        left.append(p["name"] + "\n", style=f"bold {name_style}")
        left.append(f"{p['session_count']} sessions", style=MUTED)

        right = Text(justify="right")
        right.append(fmt_cost(p["total_cost"]) + "\n", style=f"bold {GREEN}")
        right.append(fmt_tokens(p["total_tokens"]), style=MUTED)

        grid.add_row(left, right)
        is_selected = i == selected
        rows.append(
            Panel(
                grid,
                border_style=SELECTED_BORDER if is_selected else PANEL_BORDER,
                padding=(0, 1),
            )
        )

    if not rows:
        rows.append(Text("No projects", style=MUTED))
    return Group(*rows)

def render_project_detail(p: dict, ops_scroll: int = 0) -> list:
    panels = []

    title = Text()
    title.append(p["name"], style=f"bold {TEXT}")
    title.append("  overview", style=MUTED)
    metrics = Columns(
        [
            metric_card(fmt_tokens(p["total_tokens"]), "i/o tokens", CYAN),
            metric_card(fmt_tokens(p.get("billable_tokens", p["total_tokens"])), "billable tokens", MAGENTA),
            metric_card(fmt_cost(p["total_cost"]), "total cost", GREEN),
            metric_card(str(p["session_count"]), "sessions", TEXT),
            metric_card(f"{p['compact_count']}×", "compacted", YELLOW),
        ],
        equal=True,
        expand=True,
    )
    panels.append(Group(title, metrics))

    sessions = p.get("sessions", [])
    primary, collapsed = split_sessions_for_display(sessions)
    if primary:
        header = Text()
        header.append(
            f"{'current' if primary.get('active') else 'latest'} session  #{primary['id']}",
            style=f"bold {TEXT}",
        )
        header.append("  latest request", style=MUTED)

        request_cards = [
            metric_card(
                fmt_tokens(primary.get("latest_input_tokens", primary.get("context_now", 0))),
                "input tokens",
                CYAN,
            ),
            metric_card(fmt_cost(primary["total_cost"]), "session cost", GREEN),
        ]
        if primary.get("cache_read"):
            request_cards.insert(
                1,
                metric_card(fmt_tokens(primary["cache_read"]), "cache hit", GREEN),
            )
        if primary.get("cache_write"):
            request_cards.insert(
                min(len(request_cards), 2),
                metric_card(fmt_tokens(primary["cache_write"]), "cache write", MAGENTA),
            )

        note = Text(
            "Based on latest JSONL usage; exact context-window occupancy is not exposed.",
            style=MUTED,
        )

        panels.append(
            Panel(
                Group(
                    header,
                    Columns(request_cards, equal=True, expand=True),
                    note,
                ),
                border_style=PANEL_BORDER,
            )
        )

    tool_totals = p.get("tool_totals", {})
    if tool_totals:
        max_tok = max((v["tokens"] for v in tool_totals.values()), default=1)
        tt = Table.grid(expand=True)
        tt.add_column(ratio=2)
        tt.add_column(ratio=3)
        tt.add_column(ratio=2, justify="right")

        order = sorted(tool_totals.items(), key=lambda x: abs(x[1]["tokens"]), reverse=True)
        for tool, stats in order:
            tok = stats["tokens"]
            if tool == "compact":
                label = Text("compact", style=f"bold {YELLOW}")
                meter = Text("─" * 24, style=YELLOW)
                meta = Text(justify="right")
                meta.append(f"-{fmt_tokens(abs(tok))}  ", style=f"bold {YELLOW}")
                meta.append("saved", style=MUTED)
            else:
                label_style = {
                    "bash": CYAN,
                    "file_read": "#7cc7ff",
                    "file_write": GREEN,
                    "web_search": MAGENTA,
                }.get(tool, TEXT)
                label = Text(tool, style=f"bold {label_style}")
                meter = bar(abs(tok), max_tok, 24)
                meta = Text(justify="right")
                meta.append(fmt_tokens(tok), style=f"bold {TEXT}")
                meta.append(f"  {fmt_cost(stats['cost'])}", style=MUTED)
                meta.append(f"  {stats['count']} calls", style=MUTED)
            tt.add_row(label, meter, meta)

        panels.append(Panel(tt, title=Text("tool breakdown", style=MUTED),
                            border_style=PANEL_BORDER))

    if sessions:
        cards = []
        if primary:
            head = Table.grid(expand=True)
            head.add_column(ratio=3)
            head.add_column(ratio=1, justify="right")

            left = Text()
            left.append("● " if primary.get("active") else "  ",
                        style=GREEN if primary.get("active") else MUTED)
            left.append(f"#{primary['id']}", style=f"bold {CYAN if primary.get('active') else TEXT}")
            if primary.get("active"):
                left.append("  active", style=f"bold {GREEN}")
            else:
                left.append("  latest", style=MUTED)

            right = Text(fmt_session_time(primary.get("started_at")), style=MUTED, justify="right")
            head.add_row(left, right)

            meta = Text()
            meta.append(f"{fmt_tokens(primary['total_tokens'])} tokens", style=TEXT)
            meta.append(f"  {fmt_cost(primary['total_cost'])}", style=MUTED)
            if primary["compact_count"]:
                meta.append(f"  {primary['compact_count']}x compact", style=f"bold {YELLOW}")
            meta.append(f"  bash {primary.get('bash_count', 0)}", style=MUTED)

            cards.append(
                Panel(
                    Group(head, meta),
                    border_style=ACTIVE_BORDER if primary.get("active") else SELECTED_BORDER,
                    padding=(0, 1),
                )
            )

        if collapsed:
            collapsed_tokens = sum(s.get("total_tokens", 0) for s in collapsed)
            collapsed_cost = sum(s.get("total_cost", 0) for s in collapsed)
            collapsed_text = Text()
            collapsed_text.append(f"{len(collapsed)} older sessions collapsed", style=f"bold {MUTED}")
            collapsed_text.append(f"  {fmt_tokens(collapsed_tokens)} tokens", style=MUTED)
            collapsed_text.append(f"  {fmt_cost(collapsed_cost)}", style=MUTED)
            cards.append(Panel(collapsed_text, border_style=PANEL_BORDER, padding=(0, 1)))

        panels.append(Panel(Group(*cards), title=Text("sessions", style=MUTED),
                            border_style=PANEL_BORDER))

    if primary:
        ops = list(reversed(primary.get("operations", [])))
        compact_events = primary.get("compact_events", [])

        ot = Table(box=box.SIMPLE, show_header=True, header_style=MUTED,
                   expand=True, padding=(0, 1))
        ot.add_column("time", min_width=5, max_width=9)
        ot.add_column("tool", min_width=4, max_width=10)
        ot.add_column("description", ratio=1, min_width=5)
        ot.add_column("tokens", justify="right", min_width=6, max_width=10)

        all_events = []
        for op in ops:
            all_events.append(("op", op))
        for ce in compact_events:
            all_events.append(("compact", ce))
        all_events.sort(key=lambda x: -(x[1].get("ts", 0) if isinstance(x[1], dict) else 0))

        # Auto-scroll through operations: show 8 at a time, cycling
        VISIBLE_OPS = 8
        total_events = len(all_events)
        if total_events > VISIBLE_OPS:
            start = (ops_scroll * 2) % max(1, total_events - VISIBLE_OPS + 1)
            visible = all_events[start : start + VISIBLE_OPS]
        else:
            visible = all_events[:VISIBLE_OPS]

        for kind, ev in visible:
            if kind == "op":
                tok = ev["tokens"]
                color = GREEN if tok < 2000 else YELLOW if tok < 6000 else RED
                ot.add_row(
                    fmt_time(ev.get("ts")),
                    Text(ev["tool"], style=CYAN),
                    Text(ev.get("description", ""), style=MUTED),
                    Text(f"+{fmt_tokens(tok)}", style=color),
                )
            else:
                ot.add_row(
                    fmt_time(ev.get("ts")),
                    Text("compact", style=f"bold {YELLOW}"),
                    Text(f"{fmt_tokens(ev['before'])} -> {fmt_tokens(ev['after'])}", style=MUTED),
                    Text(f"-{fmt_tokens(ev['saved'])}", style=YELLOW),
                )

        panels.append(Panel(ot, title=Text("recent operations", style=MUTED),
                            border_style=PANEL_BORDER))

    return panels

# ── keyboard reader ────────────────────────────────────────────────────────

def _read_keys(key_queue: queue.Queue, stop_event: threading.Event):
    """Background thread: put single keystrokes into key_queue.

    Reads stdin in raw (cbreak) mode so arrow keys and 'q' are available
    without waiting for Enter. Restores terminal settings on exit.
    """
    fd = sys.stdin.fileno()
    try:
        old_settings = termios.tcgetattr(fd)
    except termios.error:
        return  # not a real tty (e.g. in tests) — silently do nothing

    try:
        tty.setcbreak(fd)
        pending = ""
        while not stop_event.is_set():
            ready, _, _ = select.select([fd], [], [], UI_TICK)
            if not ready:
                continue

            try:
                data = os.read(fd, 64)
            except OSError:
                continue
            if not data:
                continue

            pending += data.decode(errors="ignore")
            keys, pending = _extract_keys_from_buffer(pending)
            for key in keys:
                key_queue.put(key)
    except Exception:
        pass
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        except Exception:
            pass


# ── main loop ──────────────────────────────────────────────────────────────

def run_tui():
    from rich.console import Group as RichGroup

    selected    = 0
    state       = None
    key_queue   = queue.Queue()
    state_queue = queue.Queue(maxsize=1)
    stop_event  = threading.Event()
    dirty       = True
    ops_scroll  = 0  # auto-scroll offset for recent operations
    frame_count = 0  # increments every UI tick

    key_thread = threading.Thread(target=_read_keys, args=(key_queue, stop_event), daemon=True)
    key_thread.start()
    fetch_thread = threading.Thread(target=_poll_state, args=(state_queue, stop_event), daemon=True)
    fetch_thread.start()

    try:
        with Live(console=console, refresh_per_second=max(1.0 / UI_TICK, 1.0),
                  screen=False, auto_refresh=False, transient=True) as live:
            while True:
                # Drain key queue
                while True:
                    try:
                        key = key_queue.get_nowait()
                    except queue.Empty:
                        break
                    if key == "quit":
                        return
                    elif key == "up":
                        new_selected = max(0, selected - 1)
                        if new_selected != selected:
                            selected = new_selected
                            dirty = True
                    elif key == "down":
                        n = len(state.get("projects", [])) if state else 0
                        new_selected = min(selected + 1, max(0, n - 1))
                        if new_selected != selected:
                            selected = new_selected
                            dirty = True

                latest_state = None
                while True:
                    try:
                        latest_state = state_queue.get_nowait()
                    except queue.Empty:
                        break
                if latest_state is not None:
                    state = latest_state
                    dirty = True

                if not state:
                    if dirty:
                        live.update(Panel("Cannot connect to cc-monitor daemon.\n"
                                          "Run: cc-monitor",
                                          title="cc-monitor"), refresh=True)
                        dirty = False
                    time.sleep(UI_TICK)
                    continue

                frame_count += 1
                # Auto-advance operations scroll every ~3 seconds (60 frames)
                if frame_count % 60 == 0:
                    ops_scroll += 1
                    dirty = True

                if not dirty:
                    time.sleep(UI_TICK)
                    continue

                projects = state.get("projects", [])
                new_selected = min(selected, max(0, len(projects) - 1))
                if new_selected != selected:
                    selected = new_selected

                # header
                total_all = fmt_cost(state.get("total_cost_all_time", 0))
                updated  = fmt_time(state.get("updated_at"))

                header = Text()
                header.append("cc-monitor", style=f"bold {TEXT}")
                header.append("  ")
                header.append("● hook" if state.get("hook_ok") else "✗ hook",
                              style=GREEN if state.get("hook_ok") else RED)
                header.append("  ")
                header.append("● jsonl" if state.get("jsonl_ok") else "✗ jsonl",
                              style=GREEN if state.get("jsonl_ok") else RED)
                header.append(f"  refreshed {updated}", style=MUTED)
                header.append("  total (all time): ", style=MUTED)
                header.append(total_all, style=f"bold {GREEN}")

                # spike alerts
                spike_alerts = state.get("spike_alerts", [])
                alert_panels = []
                if spike_alerts:
                    alert_text = Text()
                    alert_text.append("⚠ ", style=f"bold {RED}")
                    parts = []
                    for a in spike_alerts:
                        parts.append(f"{a['project']} +{fmt_cost(a['delta'])}")
                    alert_text.append("  ·  ".join(parts), style=RED)
                    alert_panels.append(Panel(alert_text, border_style=RED, padding=(0, 1)))
                    if not getattr(run_tui, "_alert_rang", False):
                        console.bell()
                        run_tui._alert_rang = True
                else:
                    run_tui._alert_rang = False

                # left panel: project list
                proj_table = render_project_list(projects, selected)
                left = Panel(proj_table, title=Text("PROJECTS", style=MUTED),
                             border_style=PANEL_BORDER, width=34)

                # right panel: detail
                if projects:
                    right_content = Group(*render_project_detail(projects[selected], ops_scroll=ops_scroll))
                    right = right_content
                else:
                    right = Panel("No projects found.\nMake sure Claude Code has been used.",
                                  border_style=PANEL_BORDER)

                body = Table.grid(expand=True)
                body.add_column(width=34)
                body.add_column(ratio=1)
                body.add_row(left, right)

                full_parts = [
                    Panel(header, border_style=PANEL_BORDER, padding=(0, 1)),
                ]
                full_parts.extend(alert_panels)
                full_parts.extend([
                    body,
                    Panel(
                        Text(f"↑↓ select project  ·  q quit  ·  refreshes every {REFRESH}s",
                             style=MUTED),
                        border_style=PANEL_BORDER, padding=(0, 1)
                    ),
                ])
                full = RichGroup(*full_parts)
                live.update(full, refresh=True)
                dirty = False
                time.sleep(UI_TICK)
    finally:
        stop_event.set()
        key_thread.join(timeout=0.3)
        fetch_thread.join(timeout=0.3)

def main():
    if not HAS_RICH:
        print("rich not installed. Run: pip install rich")
        sys.exit(1)
    try:
        run_tui()
    except KeyboardInterrupt:
        console.print("\nStopped.", style="dim")

if __name__ == "__main__":
    main()
