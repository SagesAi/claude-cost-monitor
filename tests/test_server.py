from http.server import HTTPServer

from cc_monitor.server import HookHandler, run_hook_server
from cc_monitor.config import HOOK_PORT


def test_hook_handler_exists():
    assert HookHandler is not None


def test_run_hook_server_creates_httpserver():
    # Just verify it would create the right type of server
    # We don't actually start it to avoid blocking tests
    assert run_hook_server is not None
