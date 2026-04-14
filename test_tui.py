from tui import _extract_keys_from_buffer, split_sessions_for_display


def test_extract_keys_arrow_sequences():
    keys, rest = _extract_keys_from_buffer("\x1b[A\x1b[B")
    assert keys == ["up", "down"]
    assert rest == ""


def test_extract_keys_alt_arrow_sequences():
    keys, rest = _extract_keys_from_buffer("\x1bOA\x1bOB")
    assert keys == ["up", "down"]
    assert rest == ""


def test_extract_keys_with_quit_keys():
    keys, rest = _extract_keys_from_buffer("qQ\x03")
    assert keys == ["quit", "quit", "quit"]
    assert rest == ""


def test_extract_keys_keeps_incomplete_escape_for_next_chunk():
    keys1, rest1 = _extract_keys_from_buffer("\x1b")
    assert keys1 == []
    assert rest1 == "\x1b"

    keys2, rest2 = _extract_keys_from_buffer(rest1 + "[A")
    assert keys2 == ["up"]
    assert rest2 == ""


def test_split_sessions_prefers_active_session():
    sessions = [
        {"id": "old1", "active": False},
        {"id": "live1", "active": True},
        {"id": "old2", "active": False},
    ]
    primary, collapsed = split_sessions_for_display(sessions)
    assert primary["id"] == "live1"
    assert [s["id"] for s in collapsed] == ["old1", "old2"]


def test_split_sessions_falls_back_to_latest_session():
    sessions = [
        {"id": "latest", "active": False},
        {"id": "older", "active": False},
    ]
    primary, collapsed = split_sessions_for_display(sessions)
    assert primary["id"] == "latest"
    assert [s["id"] for s in collapsed] == ["older"]
