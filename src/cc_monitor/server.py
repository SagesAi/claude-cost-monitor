"""HTTP hook server for cc-monitor."""

from __future__ import annotations

import json
from http.server import HTTPServer, BaseHTTPRequestHandler

from .config import CLAUDE_DIR, HOOK_PORT, append_hook_server_log
from .globals import STATE, SCAN_NOW


class HookHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # silence default logging

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            body   = self.rfile.read(length)
            event  = json.loads(body)
            STATE.add_hook_event(event)
            append_hook_server_log(
                "received "
                f"tool={event.get('tool_name', 'unknown') or 'unknown'} "
                f"session={event.get('session_id', 'unknown') or 'unknown'} "
                f"from={self.client_address[0]}"
            )

            # Enrich session with hook timing data
            session_id = event.get("session_id", "")
            tool_name  = event.get("tool_name", "")
            hook_type  = event.get("hook_type", "")

            if hook_type == "PostToolUse":
                # Trigger an immediate JSONL scan so token/cost updates do not
                # have to wait for the next periodic watcher tick.
                SCAN_NOW.set()

            if session_id and tool_name and hook_type == "PostToolUse":
                # find session across projects
                for proj in STATE.projects.values():
                    if session_id in proj.sessions:
                        s = proj.sessions[session_id]
                        duration = event.get("duration_ms", 0)
                        # Could enrich operations with exact timing here
                        break

            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
        except Exception as exc:
            append_hook_server_log(f"error type={type(exc).__name__}")
            self.send_response(400)
            self.end_headers()

    def do_GET(self):
        if self.path == "/state":
            snap = json.dumps(STATE.snapshot(claude_dir_exists=CLAUDE_DIR.exists()), default=str).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(snap)
        else:
            self.send_response(404)
            self.end_headers()


def run_hook_server():
    server = HTTPServer(("127.0.0.1", HOOK_PORT), HookHandler)
    server.serve_forever()
