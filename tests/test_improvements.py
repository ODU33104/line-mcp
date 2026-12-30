"""Regression tests: abuse cooldown, validation, env parsing, doctor helpers."""

from __future__ import annotations

import os
import stat

import pytest


def test_env_int_never_crashes(monkeypatch):
    from line_mcp import server

    monkeypatch.setenv("LINE_MAX_SENDS_PER_MIN", "not-a-number")
    assert server._env_int("LINE_MAX_SENDS_PER_MIN", 10, 1, 60) == 10
    monkeypatch.setenv("LINE_MAX_SENDS_PER_MIN", "0")
    assert server._env_int("LINE_MAX_SENDS_PER_MIN", 10, 1, 60) == 1
    monkeypatch.setenv("LINE_MAX_SENDS_PER_MIN", "9999")
    assert server._env_int("LINE_MAX_SENDS_PER_MIN", 10, 1, 60) == 60


def test_abuse_signal_trips_cooldown():
    from okline.exceptions import LineApiError
    from line_mcp import server

    server._sends.clear()
    server._blocked_until = 0.0

    @server._friendly_errors
    def boom():
        raise LineApiError("too much", code=35)

    with pytest.raises(RuntimeError, match="アクセス制限"):
        boom()
    with pytest.raises(RuntimeError, match="一時停止"):
        server._send_guard()
    server._blocked_until = 0.0
    server._sends.clear()


def test_validation_rejects_empty_and_non_numeric():
    from line_mcp import server

    with pytest.raises(ValueError):
        server._require_chat("  ")
    with pytest.raises(ValueError):
        server._require_id("abc")
    assert server._require_id(" 123 ") == "123"
    with pytest.raises(ValueError, match="name must not be empty"):
        server.line_find_contact.sync("   ")
    with pytest.raises(ValueError, match="text must not be empty"):
        server.line_send.sync("uA", "  ")


def test_download_never_overwrites(tmp_path, monkeypatch):
    from line_mcp import client as C

    monkeypatch.setattr(C, "download_media", lambda api, mid, chat_id=None: (b"data", "image/jpeg"))
    monkeypatch.setattr(C, "lookup_message", lambda api, mid, chat_id=None: {})
    a = C.download_media_to_file(None, "123", save_dir=str(tmp_path))
    b = C.download_media_to_file(None, "123", save_dir=str(tmp_path))
    assert a["path"] != b["path"]
    assert stat.S_IMODE(os.stat(b["path"]).st_mode) == 0o600


def test_poll_seconds_robust(monkeypatch):
    from line_mcp import store as S

    monkeypatch.setenv("LINE_MCP_POLL_SECONDS", "junk")
    assert S._poll_seconds() == 60
    monkeypatch.setenv("LINE_MCP_POLL_SECONDS", "1")
    assert S._poll_seconds() == 15
