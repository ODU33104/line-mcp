"""Tests for smart helpers (reply context / schedule / reminders / unanswered / notes)."""

from __future__ import annotations

import os
import stat
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
# Wednesday 2026-12-30 09:00 JST
NOW = datetime(2026, 12, 30, 9, 0, tzinfo=JST)


def _msg(mid, chat, text, dt, *, sender="A", from_me=False, chat_name=None):
    return {
        "id": str(mid), "chat_id": chat, "chat_name": chat_name or chat,
        "sender_name": sender, "from": "u" + sender, "from_me": from_me,
        "text": text, "created_ms": int(dt.timestamp() * 1000),
        "time": dt.isoformat(), "unsent": False,
    }


def test_reply_context_unanswered_tail_and_angles():
    from line_mcp import smart as SM

    msgs = [
        _msg(1, "c1", "おはよう", NOW - timedelta(hours=3), sender="睦恵"),
        _msg(2, "c1", "おはよう！", NOW - timedelta(hours=3), sender="me", from_me=True),
        _msg(3, "c1", "明日の夕食、何時頃になる？確認お願い", NOW - timedelta(hours=1), sender="睦恵"),
    ]
    out = SM.reply_context(msgs, chat_id="c1", chat_name="家族",
                           contact_note="夕食は19時目安")
    assert [m["id"] for m in out["unanswered"]] == ["3"]
    assert [m["id"] for m in out["open_questions"]] == ["3"]
    assert out["contact_note"] == "夕食は19時目安"
    assert any("question" in a for a in out["suggested_reply_angles"])
    assert any("date/time" in a for a in out["suggested_reply_angles"])
    assert out["marks_read"] is False


def test_reply_context_nothing_unanswered():
    from line_mcp import smart as SM

    msgs = [_msg(1, "c1", "了解", NOW, sender="me", from_me=True)]
    out = SM.reply_context(msgs)
    assert out["unanswered"] == []
    assert any("nothing unanswered" in a for a in out["suggested_reply_angles"])


def test_extract_schedule_relative_and_explicit():
    from line_mcp import smart as SM

    msgs = [
        _msg(1, "c1", "明日の会議、10時集合でお願いします", NOW),
        _msg(2, "c1", "1月5日 午後2時30分から面接です", NOW),
        _msg(3, "c2", "来週金曜までに提出してください", NOW),
        _msg(4, "c2", "了解です", NOW),
        _msg(5, "c2", "明日10時集合", NOW, from_me=True),  # mine: excluded
    ]
    out = SM.extract_schedule(msgs, now=NOW)
    by_id = {c["id"]: c for c in out["candidates"]}
    assert set(by_id) == {"1", "2", "3"}
    assert by_id["1"]["resolved_at"].startswith("2026-12-31T10:00")
    assert by_id["1"]["confidence"] == "high"
    assert by_id["2"]["resolved_at"].startswith("2027-01-05T14:30")  # next year
    assert by_id["3"]["kind"] == "deadline"
    # NOW is Wed 2026-12-30; 来週金曜 = 2027-01-08
    assert by_id["3"]["resolved_at"].startswith("2027-01-08")
    assert out["marks_read"] is False


def test_extract_schedule_uses_message_timestamp():
    from line_mcp import smart as SM

    # Sent yesterday saying 明日 -> resolves to today, not tomorrow.
    msgs = [_msg(1, "c1", "明日9時に集合", NOW - timedelta(days=1))]
    out = SM.extract_schedule(msgs, now=NOW)
    assert out["candidates"][0]["resolved_at"].startswith("2026-12-30T09:00")


def test_reminders_due_and_overdue():
    from line_mcp import smart as SM

    msgs = [
        _msg(1, "c1", "明日までに提出お願いします", NOW),
        _msg(2, "c1", "昨日が期限でした、支払いお願いします", NOW),
        _msg(3, "c1", "今日はいい天気", NOW),
    ]
    out = SM.reminders(msgs, now=NOW)
    ids = [r["id"] for r in out["reminders"]]
    assert ids == ["2", "1"]  # soonest (overdue) first
    assert out["reminders"][0]["overdue"] is True
    assert out["reminders"][1]["overdue"] is False
    assert out["reminders"][1]["due_at"].startswith("2026-12-31")


def test_unanswered_age_and_ranking():
    from line_mcp import smart as SM

    chats = [
        {"chat_id": "c1", "name": "家族", "unread": 1,
         "last_message": {"text": "夕食どうする？", "from_me": False,
                          "sender_name": "睦恵",
                          "time": (NOW - timedelta(hours=10)).isoformat()}},
        {"chat_id": "c2", "name": "仕事", "unread": 0,
         "last_message": {"text": "緊急です、返信ください", "from_me": False,
                          "sender_name": "上司",
                          "time": (NOW - timedelta(hours=5)).isoformat()}},
        {"chat_id": "c3", "name": "返信済み", "unread": 0,
         "last_message": {"text": "了解", "from_me": True,
                          "sender_name": "me",
                          "time": (NOW - timedelta(hours=30)).isoformat()}},
        {"chat_id": "c4", "name": "新しい", "unread": 2,
         "last_message": {"text": "今着いた", "from_me": False,
                          "sender_name": "友",
                          "time": (NOW - timedelta(minutes=30)).isoformat()}},
    ]
    out = SM.unanswered(chats, min_age_hours=4, now=NOW)
    ids = [c["chat_id"] for c in out["chats"]]
    assert set(ids) == {"c1", "c2"}  # mine + too-new excluded
    assert ids[0] == "c2"  # urgent/reply-requested ranks first
    assert out["chats"][0]["age_hours"] == 5.0
    assert out["marks_read"] is False


def test_notes_roundtrip_and_permissions(tmp_path, monkeypatch):
    from line_mcp import notes as N

    path = tmp_path / "notes.json"
    monkeypatch.setenv("LINE_MCP_NOTES", str(path))
    assert N.get("u1")["found"] is False
    assert N.save("u1", "仕事の上司。返信は丁寧に", name="上司")["saved"] is True
    got = N.get("u1")
    assert got["found"] is True and got["name"] == "上司"
    assert "丁寧" in got["note"]
    assert N.save("u1", "更新メモ")["updated_existing"] is True
    assert [n["key"] for n in N.list_all()] == ["u1"]
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert N.delete("u1")["deleted"] is True
    assert N.delete("u1")["deleted"] is False
    assert N.list_all() == []


def test_notes_validation(tmp_path, monkeypatch):
    import pytest

    from line_mcp import notes as N

    monkeypatch.setenv("LINE_MCP_NOTES", str(tmp_path / "notes.json"))
    with pytest.raises(ValueError):
        N.save("", "メモ")
    with pytest.raises(ValueError):
        N.save("u1", "  ")
    with pytest.raises(ValueError):
        N.save("u1", "x" * 2001)


def test_smart_tools_registered():
    import asyncio

    from line_mcp import server

    tools = asyncio.run(server.mcp.list_tools())
    by_name = {t.name: t for t in tools}
    for name in ("line_reply_context", "line_extract_schedule",
                 "line_reminders", "line_unanswered",
                 "line_note_get", "line_note_list"):
        assert name in by_name, name
        assert by_name[name].annotations.readOnlyHint is True, name
    for name in ("line_note_save", "line_note_delete"):
        assert name in by_name, name
        assert by_name[name].annotations.readOnlyHint is False, name
        assert by_name[name].annotations.destructiveHint is False, name
