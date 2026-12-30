"""Read-only summaries over chats/messages already fetched elsewhere.

Pure functions (no network, no store access) so they are easy to test and
cannot mark anything read or send anything. They exist for periodic checks
("what's important this morning?") where dumping every raw message would
waste the client's context and bury the one message that matters.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict

_PREVIEW_CHARS = 120


def _preview(text: str | None) -> str | None:
    if not text:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= _PREVIEW_CHARS else text[: _PREVIEW_CHARS - 3] + "..."


def _ms(m: dict) -> int:
    try:
        return int(m.get("created_ms") or 0)
    except (TypeError, ValueError):
        return 0


# -- unread summary -----------------------------------------------------------


def unread_summary(chats: list[dict], *, limit: int = 20) -> dict:
    """Summarise unread chats from ``client.chats_to_list`` output.

    Sorted by unread count, then most recent activity. Marks nothing read.
    """
    unread = [c for c in chats if isinstance(c, dict) and (c.get("unread") or 0) > 0]
    unread.sort(
        key=lambda c: (c.get("unread") or 0, (c.get("last_message") or {}).get("time") or ""),
        reverse=True,
    )
    items = []
    for c in unread[:limit]:
        last = c.get("last_message") or {}
        items.append(
            {
                "chat_id": c.get("chat_id"),
                "chat_name": c.get("name"),
                "unread": c.get("unread"),
                "last_sender": last.get("sender_name"),
                "last_from_me": last.get("from_me"),
                "last_time": last.get("time"),
                "last_preview": _preview(last.get("text")),
            }
        )
    return {
        "unread_chats": len(unread),
        "unread_messages": sum(c.get("unread") or 0 for c in unread),
        "chats": items,
        "truncated": len(unread) > limit,
        "marks_read": False,
    }


# -- digest -------------------------------------------------------------------


def digest(messages: list[dict], *, samples_per_chat: int = 3) -> dict:
    """Group recent messages by chat: counts, senders, latest samples.

    ``messages`` are store dicts (oldest first, with chat_id/chat_name).
    Samples are the newest few per chat, oldest first, text truncated —
    enough to decide what to open with line_read, without dumping everything.
    """
    groups: "OrderedDict[str, list[dict]]" = OrderedDict()
    for m in messages:
        if not isinstance(m, dict) or m.get("unsent"):
            continue
        groups.setdefault(str(m.get("chat_id") or ""), []).append(m)

    chats = []
    for chat_id, msgs in groups.items():
        msgs.sort(key=_ms)
        senders = Counter(
            m.get("sender_name") or m.get("from") or "?" for m in msgs if not m.get("from_me")
        )
        samples = [
            {
                "id": m.get("id"),
                "sender": m.get("sender_name"),
                "from_me": bool(m.get("from_me")),
                "time": m.get("time"),
                "preview": _preview(m.get("text")),
            }
            for m in msgs[-samples_per_chat:]
        ]
        chats.append(
            {
                "chat_id": chat_id,
                "chat_name": msgs[-1].get("chat_name") or chat_id,
                "count": len(msgs),
                "senders": [{"name": n, "count": c} for n, c in senders.most_common()],
                "first_time": msgs[0].get("time"),
                "last_time": msgs[-1].get("time"),
                "samples": samples,
            }
        )
    chats.sort(key=lambda c: c["last_time"] or "", reverse=True)
    return {
        "total_messages": sum(c["count"] for c in chats),
        "chat_count": len(chats),
        "chats": chats,
        "marks_read": False,
    }


# -- important candidates -----------------------------------------------------

# (score, reason, pattern). Heuristics only: every hit carries its reasons so
# the client/user can judge; nothing is hidden, just ranked.
_RULES: list[tuple[int, str, "re.Pattern[str]"]] = [
    (3, "urgent wording / 緊急そうな表現",
     re.compile(r"緊急|至急|急いで|大至急|urgent|asap|immediately", re.I)),
    (2, "deadline / 期限・締切",
     re.compile(r"期限|締切|締め切り|までにお願い|までに|deadline|due (by|date)", re.I)),
    (2, "reply requested / 返信・確認のお願い",
     re.compile(r"返信|ご確認|確認お願い|確認して|教えて|回答|reply|please confirm|let me know", re.I)),
    (2, "schedule / 予定・日時",
     re.compile(r"明日|明後日|今日|今夜|来週|\d{1,2}月\d{1,2}日|\d{1,2}[:時]\d{0,2}分?|集合|会議|打合せ|打ち合わせ|予約|tomorrow|meeting|appointment", re.I)),
    (1, "question / 質問",
     re.compile(r"[?？]\s*$|ですか|ますか|でしょうか|どう思|いかが", re.I)),
    (1, "money / お金・支払い",
     re.compile(r"支払|請求|振込|入金|料金|金額|円|payment|invoice|¥", re.I)),
    (1, "change/cancel / 変更・中止",
     re.compile(r"変更|中止|延期|キャンセル|欠席|休みます|遅れます|reschedul|cancel", re.I)),
]

_OFFICIAL_HINT = re.compile(r"公式|official", re.I)


def score_message(m: dict) -> tuple[int, list[str]]:
    text = str(m.get("text") or "")
    score, reasons = 0, []
    for points, reason, pattern in _RULES:
        if pattern.search(text):
            score += points
            reasons.append(reason)
    # Broadcast/official accounts are usually notifications, not personal
    # action items; keep them visible but ranked below personal messages.
    if _OFFICIAL_HINT.search(str(m.get("chat_name") or "")):
        score -= 2
        reasons.append("official/broadcast chat (ranked lower) / 公式・通知系のため低め")
    return score, reasons


def important(messages: list[dict], *, limit: int = 20, min_score: int = 2) -> dict:
    """Rank likely-important incoming messages with explicit reasons.

    Heuristic keyword scoring (Japanese + English). Own messages and unsent
    messages are excluded. This is a candidate list, not a verdict: the
    reasons are included so nothing has to be taken on faith.
    """
    hits = []
    for m in messages:
        if not isinstance(m, dict) or m.get("from_me") or m.get("unsent"):
            continue
        score, reasons = score_message(m)
        if score < min_score:
            continue
        hits.append(
            {
                "id": m.get("id"),
                "chat_id": m.get("chat_id"),
                "chat_name": m.get("chat_name"),
                "sender": m.get("sender_name"),
                "time": m.get("time"),
                "preview": _preview(m.get("text")),
                "score": score,
                "reasons": reasons,
                "_ms": _ms(m),
            }
        )
    hits.sort(key=lambda h: (h["score"], h["_ms"]), reverse=True)
    for h in hits:
        del h["_ms"]
    return {
        "candidates": hits[:limit],
        "total_candidates": len(hits),
        "truncated": len(hits) > limit,
        "min_score": min_score,
        "marks_read": False,
        "note": "Heuristic candidates with reasons, not a verdict. "
                "Open the chat with line_read before acting.",
    }
