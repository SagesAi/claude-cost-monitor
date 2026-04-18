"""Global shared state for cc-monitor."""

import threading
from .state import State

STATE = State()
SCAN_NOW = threading.Event()
