import json
import tempfile
import time
from pathlib import Path

from cc_monitor.models import Session
from cc_monitor.parser import derive_project_name, parse_jsonl_file, tool_key_for_name, describe_tool_use


def make_jsonl(entries: list[dict]) -> Path:
    """Write a list of dicts as JSONL to a temp file; return its Path."""
    tmp = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False, mode="w")
    for e in entries:
        tmp.write(json.dumps(e) + "\n")
    tmp.close()
    return Path(tmp.name)


def make_usage_entry(input_tokens, output_tokens, cache_read=0, cache_write=0,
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


class TestDeriveProjectName:
    def test_simple_project(self):
        assert derive_project_name("-home-user-code-myapp") == "code-myapp"

    def test_hyphenated_project_name(self):
        result = derive_project_name("-home-user-my-cool-project")
        assert result == "my-cool-project"

    def test_deep_path(self):
        result = derive_project_name("-home-user-dev-work-project-foo")
        assert result == "dev-work-project-foo"

    def test_macos_users_prefix(self):
        result = derive_project_name("-Users-zhouyibo-dev-claude_code_cost")
        assert result == "dev-claude_code_cost"

    def test_no_leading_dash(self):
        assert derive_project_name("myproject") == "myproject"


class TestTokenAccumulation:
    def test_two_messages_sum_correctly(self):
        entries = [
            make_usage_entry(input_tokens=1000, output_tokens=100),
            make_usage_entry(input_tokens=500,  output_tokens=50),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input  == 1500
        assert s.total_output == 150

    def test_smaller_message_after_larger_is_not_dropped(self):
        entries = [
            make_usage_entry(input_tokens=50_000, output_tokens=500),
            make_usage_entry(input_tokens=30_000, output_tokens=300),
            make_usage_entry(input_tokens=60_000, output_tokens=600),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input  == 140_000
        assert s.total_output == 1_400

    def test_duplicate_entries_same_message_id_count_once(self):
        entries = [
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=5000, msg_id="m1"),
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=5000, msg_id="m1"),
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=5000, msg_id="m1"),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input == 1000
        assert s.total_output == 100
        assert s.cache_read == 5000

    def test_same_message_id_with_increasing_usage_counts_delta(self):
        entries = [
            make_usage_entry(input_tokens=1000, output_tokens=100, cache_read=1000, msg_id="m1"),
            make_usage_entry(input_tokens=1300, output_tokens=150, cache_read=1200, msg_id="m1"),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert s.total_input == 1300
        assert s.total_output == 150
        assert s.cache_read == 1200

    def test_tool_attribution_survives_incremental_reads(self):
        entries = [
            {
                "timestamp": time.time(),
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Edit",
                            "input": {"file_path": "/tmp/demo.txt"},
                        }
                    ],
                },
            },
            make_usage_entry(input_tokens=1200, output_tokens=300, msg_id="m1"),
        ]
        f = make_jsonl(entries[:1])
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entries[1]) + "\n")

        parse_jsonl_file(f, s)

        assert "file_write" in s.tool_stats
        assert s.tool_stats["file_write"].tokens == 1500
        assert s.tool_stats["file_write"].count == 1

    def test_grep_operation_keeps_pattern_and_path(self):
        entries = [
            {
                "timestamp": time.time(),
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Grep",
                            "input": {"pattern": "foo_bar", "path": "/tmp/src"},
                        }
                    ],
                },
            },
            make_usage_entry(input_tokens=900, output_tokens=100, msg_id="m2"),
        ]
        f = make_jsonl(entries)
        s = Session("sid", "/proj")
        parse_jsonl_file(f, s)

        assert "grep" in s.tool_stats
        assert s.operations[-1].tool == "grep"
        assert s.operations[-1].description == "foo_bar @ /tmp/src"


class TestToolHelpers:
    def test_tool_key_mapping(self):
        assert tool_key_for_name("Bash") == "bash"
        assert tool_key_for_name("Read") == "file_read"
        assert tool_key_for_name("Write") == "file_write"
        assert tool_key_for_name("Edit") == "file_write"
        assert tool_key_for_name("WebSearch") == "web_search"

    def test_describe_tool_use(self):
        assert describe_tool_use("Bash", {"command": "ls -la"}) == "ls -la"
        assert describe_tool_use("Read", {"file_path": "/tmp/test.txt"}) == "/tmp/test.txt"

