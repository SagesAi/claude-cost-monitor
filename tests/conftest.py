import json
import tempfile
import time
from pathlib import Path

import pytest


@pytest.fixture
def make_jsonl():
    def _make(entries: list[dict]) -> Path:
        tmp = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False, mode="w")
        for e in entries:
            tmp.write(json.dumps(e) + "\n")
        tmp.close()
        return Path(tmp.name)
    return _make


@pytest.fixture
def make_usage_entry():
    def _make(input_tokens, output_tokens, cache_read=0, cache_write=0,
              model="claude-sonnet-4", ts=None, msg_id=None):
        return {
            "timestamp": ts or time.time(),
            "type": "assistant",
            "model": model,
            "message": {
                **({"id": msg_id} if msg_id else {}),
                "role": "assistant",
                "content": [],
                "usage": {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cache_read_input_tokens": cache_read,
                    "cache_creation_input_tokens": cache_write,
                },
            },
        }
    return _make
