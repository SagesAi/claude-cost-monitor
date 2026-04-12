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

console = Console()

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

def render_project_list(projects: list, selected: int) -> Table:
    t = Table(box=box.SIMPLE, show_header=True, header_style="dim",
              expand=True, padding=(0, 1))
    t.add_column("project", style="bold", min_width=14)
    t.add_column("sessions", justify="right", style="dim", min_width=7)
    t.add_column("i/o tok",  justify="right", min_width=7)
    t.add_column("cost",     justify="right", min_width=6)

    for i, p in enumerate(projects):
        name_txt = Text()
        if p.get("has_active"):
            name_txt.append("● ", style="green")
        else:
            name_txt.append("  ")
        name_txt.append(p["name"], style="bold white" if i == selected else "white")
        row_style = "on grey15" if i == selected else ""
        t.add_row(
            name_txt,
            str(p["session_count"]),
            fmt_tokens(p["total_tokens"]),
            fmt_cost(p["total_cost"]),
            style=row_style,
        )
    return t

def render_project_detail(p: dict) -> list:
    panels = []

    def metric_cell(value: str, label: str, value_style: str) -> Text:
        t = Text()
        t.append(value + "\n", style=value_style)
        t.append(label, style="dim")
        return t

    # ── metrics row ──
    metrics = Table(box=None, show_header=False, expand=True, padding=(0, 2))
    metrics.add_column(justify="center")
    metrics.add_column(justify="center")
    metrics.add_column(justify="center")
    metrics.add_column(justify="center")
    metrics.add_column(justify="center")
    metrics.add_row(
        metric_cell(fmt_tokens(p["total_tokens"]), "i/o tokens", "cyan"),
        metric_cell(fmt_tokens(p.get("billable_tokens", p["total_tokens"])), "billable tokens", "magenta"),
        metric_cell(fmt_cost(p["total_cost"]), "total cost", "green"),
        metric_cell(str(p["session_count"]), "sessions", "white"),
        metric_cell(f"{p['compact_count']}×", "compacted", "yellow"),
    )
    panels.append(Panel(metrics, title=p["name"], border_style="bright_black"))

    # ── active session context bar ──
    active = next((s for s in p.get("sessions", []) if s.get("active")), None)
    if active:
        ctx_now = active.get("context_now", 0)
        ctx_max = active.get("context_max", 200_000)
        pct     = ctx_now / max(ctx_max, 1) * 100
        b       = bar(ctx_now, ctx_max, 32)
        ctx_txt = Text()
        ctx_txt.append(f"  #{active['id']}  ")
        ctx_txt.append(b)
        ctx_txt.append(f"  {fmt_tokens(ctx_now)} / {fmt_tokens(ctx_max)}")
        pct_color = "green" if pct < 60 else "yellow" if pct < 80 else "red"
        ctx_txt.append(f"  {pct:.0f}%", style=pct_color)
        if active.get("cache_read"):
            ctx_txt.append(f"  cache hit {fmt_tokens(active['cache_read'])}", style="dim")
        if pct >= 60:
            ctx_txt.append("  ⚠ consider /compact", style="yellow")
        panels.append(Panel(ctx_txt, title="active session — context window",
                            border_style="bright_black"))

    # ── tool breakdown ──
    tool_totals = p.get("tool_totals", {})
    if tool_totals:
        max_tok = max((v["tokens"] for v in tool_totals.values()), default=1)
        tt = Table(box=box.SIMPLE, show_header=True, header_style="dim",
                   expand=True, padding=(0, 1))
        tt.add_column("tool",   min_width=10)
        tt.add_column("",       min_width=20)
        tt.add_column("tokens", justify="right", min_width=8)
        tt.add_column("cost",   justify="right", min_width=7)
        tt.add_column("calls",  justify="right", style="dim", min_width=5)

        order = sorted(tool_totals.items(),
                       key=lambda x: abs(x[1]["tokens"]), reverse=True)
        for tool, stats in order:
            tok = stats["tokens"]
            if tool == "compact":
                b_bar = bar(0, 1, 20)  # placeholder
                tt.add_row(
                    Text("compact", style="yellow"),
                    b_bar,
                    Text(f"-{fmt_tokens(abs(tok))}", style="yellow"),
                    Text("saved", style="dim"),
                    str(stats["count"]),
                )
            else:
                b_bar = bar(abs(tok), max_tok, 20)
                tt.add_row(
                    Text(tool, style="cyan"),
                    b_bar,
                    fmt_tokens(tok),
                    fmt_cost(stats["cost"]),
                    str(stats["count"]),
                )
        panels.append(Panel(tt, title="by tool — all sessions",
                            border_style="bright_black"))

    # ── sessions list ──
    sessions = p.get("sessions", [])
    if sessions:
        st = Table(box=box.SIMPLE, show_header=True, header_style="dim",
                   expand=True, padding=(0, 1))
        st.add_column("session",  min_width=10)
        st.add_column("started",  min_width=12)
        st.add_column("tokens",   justify="right", min_width=8)
        st.add_column("cost",     justify="right", min_width=7)
        st.add_column("compact",  justify="right", min_width=7)
        st.add_column("bash",     justify="right", min_width=5)

        for s in sessions[:8]:
            sid  = Text()
            if s.get("active"):
                sid.append("● ", style="green")
            else:
                sid.append("  ")
            sid.append(f"#{s['id']}", style="cyan" if s.get("active") else "white")
            st.add_row(
                sid,
                fmt_time(s.get("started_at")),
                fmt_tokens(s["total_tokens"]),
                fmt_cost(s["total_cost"]),
                Text(f"{s['compact_count']}×", style="yellow") if s["compact_count"] else "—",
                str(s.get("bash_count", 0)),
            )
        panels.append(Panel(st, title="sessions", border_style="bright_black"))

    # ── recent operations (active session) ──
    if active:
        ops = list(reversed(active.get("operations", [])))[:12]
        compact_events = active.get("compact_events", [])

        ot = Table(box=box.SIMPLE, show_header=True, header_style="dim",
                   expand=True, padding=(0, 1))
        ot.add_column("time",   min_width=10)
        ot.add_column("tool",   min_width=10)
        ot.add_column("description", min_width=30)
        ot.add_column("tokens", justify="right", min_width=8)

        # inject compact events inline
        all_events = []
        for op in ops:
            all_events.append(("op", op))
        for ce in compact_events:
            all_events.append(("compact", ce))
        all_events.sort(key=lambda x: -(x[1].get("ts", 0) if isinstance(x[1], dict) else 0))

        for kind, ev in all_events[:14]:
            if kind == "op":
                tok = ev["tokens"]
                color = "green" if tok < 2000 else "yellow" if tok < 6000 else "red"
                ot.add_row(
                    fmt_time(ev.get("ts")),
                    Text(ev["tool"], style="cyan"),
                    Text(ev.get("description", ""), style="dim", overflow="ellipsis"),
                    Text(f"+{fmt_tokens(tok)}", style=color),
                )
            else:
                ot.add_row(
                    fmt_time(ev.get("ts")),
                    Text("compact", style="yellow bold"),
                    Text(f"{fmt_tokens(ev['before'])} → {fmt_tokens(ev['after'])}", style="dim"),
                    Text(f"-{fmt_tokens(ev['saved'])}", style="yellow"),
                )

        panels.append(Panel(ot, title="recent operations — active session",
                            border_style="bright_black"))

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
                                          "Run: python monitor.py",
                                          title="cc-monitor"), refresh=True)
                        dirty = False
                    time.sleep(UI_TICK)
                    continue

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
                header.append("cc-monitor", style="bold white")
                header.append("  ")
                header.append("● hook" if state.get("hook_ok") else "✗ hook",
                              style="green" if state.get("hook_ok") else "red")
                header.append("  ")
                header.append("● jsonl" if state.get("jsonl_ok") else "✗ jsonl",
                              style="green" if state.get("jsonl_ok") else "red")
                header.append(f"  refreshed {updated}", style="dim")
                header.append("  total (all time): ", style="dim")
                header.append(total_all, style="green")

                # left panel: project list
                proj_table = render_project_list(projects, selected)
                left = Panel(proj_table, title="projects",
                             border_style="bright_black", width=36)

                # right panel: detail
                if projects:
                    right_content = Group(*render_project_detail(projects[selected]))
                    right = Panel(right_content, border_style="bright_black")
                else:
                    right = Panel("No projects found.\nMake sure Claude Code has been used.",
                                  border_style="bright_black")

                full = RichGroup(
                    Panel(header, border_style="bright_black", padding=(0, 1)),
                    Columns([left, right], expand=True),
                    Panel(
                        Text(f"↑↓ select project  ·  q quit  ·  refreshes every {REFRESH}s",
                             style="dim"),
                        border_style="bright_black", padding=(0, 1)
                    ),
                )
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
