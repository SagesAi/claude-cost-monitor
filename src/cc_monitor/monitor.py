#!/usr/bin/env python3
"""
cc-monitor: Claude Code token monitor
Tails JSONL logs + listens for hook events, aggregates by project.
"""

import os
import json
import time
import glob
import threading
import hashlib
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from http.server import HTTPServer, BaseHTTPRequestHandler

from .config import CLAUDE_DIR, HOOK_PORT
from .globals import STATE, SCAN_NOW
from .watcher import jsonl_watcher
from .server import run_hook_server

# ── Entry point ────────────────────────────────────────────────────────────

def main():
    print(f"cc-monitor starting...")
    print(f"  JSONL dir : {CLAUDE_DIR}")
    print(f"  Hook port : {HOOK_PORT}")
    print(f"  State API : http://127.0.0.1:{HOOK_PORT}/state")

    t1 = threading.Thread(target=jsonl_watcher, daemon=True)
    t1.start()

    t2 = threading.Thread(target=run_hook_server, daemon=True)
    t2.start()

    print("Running. Press Ctrl+C to stop.\n")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopped.")

if __name__ == "__main__":
    main()
