"""MCP Apps (SEP-1865): bundled UI resource + dashboard tool metadata."""

import asyncio
import json

from line_mcp import app_ui, server


def _tools():
    return {t.name: t for t in asyncio.run(server.mcp.list_tools())}


def test_dashboard_tool_links_ui_resource():
    tool = _tools()["line_dashboard"]
    dumped = tool.model_dump(by_alias=True, exclude_none=True, mode="json")
    assert dumped["_meta"]["ui"]["resourceUri"] == "ui://line/dashboard"
    assert dumped["_meta"]["ui/resourceUri"] == "ui://line/dashboard"
    assert tool.annotations.readOnlyHint is True


def test_ui_resource_listed_with_mcp_app_mime():
    resources = asyncio.run(server.mcp.list_resources())
    match = [r for r in resources if str(r.uri) == app_ui.DASHBOARD_URI]
    assert len(match) == 1
    assert match[0].mimeType == "text/html;profile=mcp-app"
    dumped = match[0].model_dump(by_alias=True, exclude_none=True, mode="json")
    assert dumped["_meta"]["ui"]["csp"] == {"connectDomains": [], "resourceDomains": []}


def test_ui_resource_read_returns_self_contained_html():
    contents = asyncio.run(server.mcp.read_resource(app_ui.DASHBOARD_URI))
    assert len(contents) == 1
    assert contents[0].mime_type == "text/html;profile=mcp-app"
    html = contents[0].content
    assert html == app_ui.DASHBOARD_HTML
    # No external resources: the page must work in a sandboxed iframe.
    assert "http://" not in html and "https://" not in html
    assert "<script src" not in html and "<link" not in html


def test_html_speaks_mcp_apps_protocol():
    html = app_ui.DASHBOARD_HTML
    for needle in (
        "ui/initialize",
        "ui/notifications/initialized",
        "ui/notifications/tool-result",
        '"tools/call"',
        'callTool("line_dashboard"',
        'callTool("line_read"',
        'callTool("line_preview_send"',
        'callTool("line_send"',
    ):
        assert needle in html, needle
    # Reads must never mark read; there is no mark-read call in the UI.
    assert "line_mark_read" not in html
    # Send only after the approval modal.
    assert 'id="approve"' in html and "approveSend" in html


def test_dashboard_returns_text_friendly_data(monkeypatch):
    chats = [
        {"chat_id": "c1", "name": "家族", "unread": 2,
         "last_message": {"text": "明日集合", "sender_name": "睦恵",
                          "from_me": False, "time": "2026-12-30T09:00:00+09:00"}},
        {"chat_id": "c2", "name": "仕事", "unread": 0,
         "last_message": {"text": "了解", "sender_name": "上司",
                          "from_me": False, "time": "2026-12-30T08:00:00+09:00"}},
    ]
    monkeypatch.setattr(server.C, "get_api", lambda: object())
    monkeypatch.setattr(server.C, "chats_to_list", lambda api, limit=30: chats)
    monkeypatch.setattr(
        server, "_recent_from_store",
        lambda since, include_mine: ([{
            "id": "1", "chat_id": "c1", "chat_name": "家族",
            "sender_name": "睦恵", "from_me": False,
            "time": "2026-12-30T09:00:00+09:00",
            "text": "明日までに返信お願い", "created_ms": 1,
        }], False),
    )
    out = server.line_dashboard.sync()
    assert out["unread"]["unread_messages"] == 2
    assert out["chats"] == chats
    assert out["important"]["candidates"][0]["chat_id"] == "c1"
    assert out["marks_read"] is False
    json.dumps(out, ensure_ascii=False)  # structured/text fallback must serialise


def test_dashboard_survives_store_disabled(monkeypatch):
    monkeypatch.setattr(server.C, "get_api", lambda: object())
    monkeypatch.setattr(server.C, "chats_to_list", lambda api, limit=30: [])

    def boom(since, include_mine):
        raise RuntimeError("the local store is disabled (LINE_MCP_STORE=off)")

    monkeypatch.setattr(server, "_recent_from_store", boom)
    out = server.line_dashboard.sync()
    assert out["important"]["candidates"] == []
    assert "store is disabled" in out["important_error"]


def test_html_bubbles_never_overflow_on_phone():
    html = app_ui.DASHBOARD_HTML
    assert "overflow-x:hidden" in html
    assert "max-width:min(78%,calc(100vw - 72px))" in html
    assert "overflow-wrap:anywhere" in html
    assert "word-break:break-word" in html


def test_html_scheduled_send_flow():
    html = app_ui.DASHBOARD_HTML
    for needle in (
        'id="schedule-btn"',
        'id="send-at"',
        'type="datetime-local"',
        'callTool("line_schedule_send"',
        'callTool("line_scheduled_list"',
        'callTool("line_scheduled_cancel"',
        "この日時で予約する",
    ):
        assert needle in html, needle
    # Scheduling still goes through preview + explicit approval.
    assert 'previewSend("schedule")' in html
    assert "line_mark_read" not in html
