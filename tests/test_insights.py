"""Tests for the read-only summary tools (unread / digest / important)."""

from __future__ import annotations


def _msg(mid, chat, text, ms, *, sender="A", from_me=False, chat_name=None, unsent=False):
    return {
        "id": str(mid), "chat_id": chat, "chat_name": chat_name or chat,
        "sender_name": sender, "from": "u" + sender, "from_me": from_me,
        "text": text, "created_ms": ms, "time": f"t{ms}", "unsent": unsent,
    }


def test_unread_summary_counts_and_sorts():
    from line_mcp import insights as I

    chats = [
        {"chat_id": "c1", "name": "家族", "unread": 2,
         "last_message": {"text": "夕食どうする？", "from_me": False,
                          "sender_name": "睦恵", "time": "2026-12-30T08:00:00+09:00"}},
        {"chat_id": "c2", "name": "仕事", "unread": 5,
         "last_message": {"text": "確認お願いします", "from_me": False,
                          "sender_name": "上司", "time": "2026-12-30T07:00:00+09:00"}},
        {"chat_id": "c3", "name": "既読", "unread": 0, "last_message": None},
    ]
    out = I.unread_summary(chats, limit=1)
    assert out["unread_chats"] == 2
    assert out["unread_messages"] == 7
    assert out["truncated"] is True
    assert out["marks_read"] is False
    assert out["chats"][0]["chat_name"] == "仕事"  # most unread first
    assert out["chats"][0]["last_sender"] == "上司"


def test_digest_groups_by_chat_with_samples():
    from line_mcp import insights as I

    msgs = [
        _msg(1, "c1", "おはよう", 1000, sender="A"),
        _msg(2, "c1", "今日の予定は？", 2000, sender="B"),
        _msg(3, "c2", "了解", 3000, sender="C"),
        _msg(4, "c1", "取り消し", 4000, sender="A", unsent=True),
        _msg(5, "c1", "x" * 200, 5000, sender="A"),
    ]
    out = I.digest(msgs, samples_per_chat=2)
    assert out["total_messages"] == 4  # unsent excluded
    assert out["chat_count"] == 2
    c1 = next(c for c in out["chats"] if c["chat_id"] == "c1")
    assert c1["count"] == 3
    assert {s["name"]: s["count"] for s in c1["senders"]} == {"A": 2, "B": 1}
    assert len(c1["samples"]) == 2
    assert c1["samples"][-1]["preview"].endswith("...")
    assert len(c1["samples"][-1]["preview"]) <= 120
    assert out["marks_read"] is False


def test_important_ranks_with_reasons_and_excludes_mine():
    from line_mcp import insights as I

    msgs = [
        _msg(1, "c1", "明日の会議、10時集合でお願いします。返信ください", 1000),
        _msg(2, "c1", "了解です", 2000),
        _msg(3, "c2", "緊急です。期限は今日までです", 3000, from_me=True),
        _msg(4, "c3", "クーポンの期限は明日までです", 4000, chat_name="お店公式"),
    ]
    out = I.important(msgs, min_score=2)
    ids = [c["id"] for c in out["candidates"]]
    assert "1" in ids
    assert "2" not in ids  # no signal
    assert "3" not in ids  # own message excluded
    top = out["candidates"][0]
    assert top["id"] == "1"
    assert any("reply" in r for r in top["reasons"])
    assert any("schedule" in r for r in top["reasons"])
    # Official/broadcast hits are kept but ranked lower with the reason shown.
    official = [c for c in out["candidates"] if c["id"] == "4"]
    if official:
        assert any("official" in r for r in official[0]["reasons"])
    assert out["marks_read"] is False


def test_important_min_score_and_limit():
    from line_mcp import insights as I

    msgs = [_msg(i, "c1", "緊急：確認お願いします", i * 1000) for i in range(5)]
    out = I.important(msgs, limit=2, min_score=2)
    assert out["total_candidates"] == 5
    assert len(out["candidates"]) == 2
    assert out["truncated"] is True
    assert I.important(msgs, min_score=99)["candidates"] == []


def test_new_tools_registered_read_only():
    import asyncio

    from line_mcp import server

    tools = asyncio.run(server.mcp.list_tools())
    by_name = {t.name: t for t in tools}
    for name in ("line_unread_summary", "line_digest", "line_important"):
        assert name in by_name, name
        assert by_name[name].annotations.readOnlyHint is True
