#!/usr/bin/env python3
"""Execute cc-monitor via `python -m cc_monitor`."""

from .cli import monitor_main

if __name__ == "__main__":
    raise SystemExit(monitor_main())
