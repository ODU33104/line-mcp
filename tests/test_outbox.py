"""Tests for scheduled sends, preview and templates (no network)."""

from __future__ import annotations

import os
import stat
import time

import pytest


@pytest.fixture()
def outbox_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LINE_MCP_OUTBOX", str(tmp_path / "outbox.json"))
    monkeypatch.setenv("LINE_MCP_TEMPLATES", str(tmp_path / "templates.json"))
    return tmp_path


def test_parse_send_at(outbox_env):
    from line_mcp import outbox as O

    now = int(time.time() * 1000)
    assert O.parse_send_at("", 30, now_ms=now) == now + 30 * 60_000
    with pytest.raises(ValueError, match="30 days"):
        O.parse_send_at("2999-01-01T09:00:00+09:00", 0, now_ms=now)
    with pytest.raises(ValueError, match="past"):
        O.parse_send_at("2000-01-01T09:00:00+09:00", 0, now_ms=now)
    with pytest.raises(ValueError, match="ISO 8601"):
        O.parse_send_at("tomorrow 9am", 0, now_ms=now)
    with pytest.raises(ValueError):
        O.parse_send_at("", 0, now_ms=now)


def test_schedule_list_cancel_and_permissions(outbox_env):
    from line_mcp import outbox as O

    item = O.schedule("c1", "明日9時集合", int(time.time() * 1000) + 3600_000, chat_name="家族")
    assert stat.S_IMODE(os.stat(O.outbox_path()).st_mode) == 0o600
    assert [i["id"] for i in O.list_items("pending")] == [item["id"]]
    assert O.due_items() == []  # not due yet
    assert O.cancel(item["id"])["cancelled"] is True
    assert O.list_items("pending") == []
    assert O.cancel(item["id"])["cancelled"] is False  # already cancelled
    assert O.cancel("nope")["error"] == "not found"


def test_run_due_sends_and_stops_on_failure(outbox_env):
    from line_mcp import outbox as O

    past = int(time.time() * 1000) - 1000
    a = O.schedule("c1", "one", past)
    b = O.schedule("c2", "two", past)
    c = O.schedule("c3", "three", past + 3600_000)

    calls = []

    def flaky(chat_id, text):
        calls.append(text)
        if text == "two":
            raise RuntimeError("rate limited")
        return {"message_id": "m1"}

    out = O.run_due(flaky)
    assert out["sent"] == [a["id"]]
    assert out["failed"]["id"] == b["id"]
    statuses = {i["id"]: i["status"] for i in O.list_items()}
    assert statuses == {a["id"]: "sent", b["id"]: "failed", c["id"]: "pending"}
    assert calls == ["one", "two"]  # stopped at first failure, no retry loop


def test_templates_render_and_missing_vars(outbox_env):
    from line_mcp import outbox as O

    saved = O.template_save("集合", "{date}の{time}に集合お願いします")
    assert saved["placeholders"] == ["date", "time"]
    assert stat.S_IMODE(os.stat(O.templates_path()).st_mode) == 0o600
    assert [t["name"] for t in O.template_list()] == ["集合"]
    assert O.template_render("集合", {"date": "明日", "time": "9時"}) == \
        "明日の9時に集合お願いします"
    with pytest.raises(ValueError, match="missing template variables"):
        O.template_render("集合", {"date": "明日"})
    with pytest.raises(ValueError, match="not found"):
        O.template_render("ない", {})
    assert O.template_delete("集合")["deleted"] is True
    assert O.template_list() == []


def test_preview_never_sends(outbox_env):
    from line_mcp import outbox as O

    p = O.preview("c1", "家族", "見て https://example.com")
    assert p["sent"] is False and p["would_send"] is True
    assert p["chat_name"] == "家族"
    assert any("URL" in w for w in p["warnings"])
    assert O.preview("c1", None, "  ")["would_send"] is False


def test_send_tools_registered_with_annotations():
    import asyncio

    from line_mcp import server

    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert tools["line_preview_send"].annotations.readOnlyHint is True
    assert tools["line_scheduled_list"].annotations.readOnlyHint is True
    assert tools["line_template_list"].annotations.readOnlyHint is True
    for name in ("line_send_template", "line_scheduled_run_due"):
        assert tools[name].annotations.readOnlyHint is False
        assert tools[name].annotations.destructiveHint is True
    for name in ("line_schedule_send", "line_scheduled_cancel",
                 "line_template_save", "line_template_delete"):
        assert name in tools
