from tui import _extract_keys_from_buffer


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
