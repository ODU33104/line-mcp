"""Smart read-only helpers: reply material, schedule/reminder extraction,
unanswered-chat detection.

Pure functions over message/chat dicts (no network, no store access), like
insights.py. Nothing here sends anything or marks anything read. Extraction
is heuristic (Japanese + English) and every candidate carries the raw text
and reasons so the client/user can judge before acting — e.g. before
registering a TimeTree event or drafting a reply.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .insights import _ms, _preview, score_message

# -- reply context ------------------------------------------------------------

_QUESTION = re.compile(r"[?？]|ですか|ますか|でしょうか|どう|いかが|教えて|can you|could you|please", re.I)
_REQUEST = re.compile(r"お願い|ください|してほしい|確認|返信|教えて|please|could you|can you", re.I)
_SCHEDULE_WORD = re.compile(r"明日|明後日|今日|来週|\d{1,2}月\d{1,2}日|\d{1,2}[:時]|集合|会議|予約", re.I)


def reply_context(messages: list[dict], *, chat_id: str = "", chat_name: str = "",
                  contact_note: str | None = None) -> dict:
    """Material for drafting a reply (the client AI writes the actual text).

    ``messages`` oldest first (line_read output). Returns the recent thread,
    the unanswered incoming tail (everything after my last message), open
    questions/requests in it, and suggested reply angles — no generated
    reply text, so nothing can be sent by accident from here.
    """
    msgs = [m for m in messages if isinstance(m, dict) and not m.get("unsent")]
    msgs.sort(key=_ms)
    last_mine = max((i for i, m in enumerate(msgs) if m.get("from_me")), default=-1)
    tail = [m for m in msgs[last_mine + 1:] if not m.get("from_me")]
    questions = [m for m in tail if _QUESTION.search(str(m.get("text") or ""))]
    requests = [m for m in tail if _REQUEST.search(str(m.get("text") or ""))]

    angles = []
    if questions:
        angles.append("answer the open question(s) / 質問に答える")
    if requests:
        angles.append("confirm you will do it (or decline with a reason) / 引き受けるか、理由付きで断る")
    if any(_SCHEDULE_WORD.search(str(m.get("text") or "")) for m in tail):
        angles.append("confirm date/time/place explicitly / 日時・場所を明示して確認する")
    if tail and not angles:
        angles.append("short acknowledgement / 短く相づち・了解")
    if not tail:
        angles.append("nothing unanswered — a new topic or a follow-up / 未返信なし")

    def brief(m: dict) -> dict:
        return {"id": m.get("id"), "sender": m.get("sender_name"),
                "from_me": bool(m.get("from_me")), "time": m.get("time"),
                "preview": _preview(m.get("text"))}

    return {
        "chat_id": chat_id or (msgs[-1].get("chat_id") if msgs else None),
        "chat_name": chat_name or (msgs[-1].get("chat_name") if msgs else None),
        "recent": [brief(m) for m in msgs[-20:]],
        "unanswered": [brief(m) for m in tail],
        "open_questions": [brief(m) for m in questions],
        "open_requests": [brief(m) for m in requests],
        "last_from_me_time": msgs[last_mine].get("time") if last_mine >= 0 else None,
        "contact_note": contact_note,
        "suggested_reply_angles": angles,
        "marks_read": False,
        "note": "Reply material only — no reply was generated or sent. "
                "Draft candidates, show them to the user, and send only with "
                "explicit approval (line_preview_send first).",
    }


# -- schedule / deadline extraction --------------------------------------------

_WEEKDAYS = {"月": 0, "火": 1, "水": 2, "木": 3, "金": 4, "土": 5, "日": 6}
_RELATIVE = [
    (re.compile(r"明後日|あさって"), 2, "明後日"),
    (re.compile(r"明日|あした|あす"), 1, "明日"),
    (re.compile(r"今日|本日|今夜|今晩"), 0, "今日"),
    (re.compile(r"昨日|きのう"), -1, "昨日"),
]
_EXPLICIT_DATE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日")
_SLASH_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})\b")
_WEEKDAY = re.compile(r"(来週|今週)?\s*([月火水木金土日])曜(?:日)?")
_TIME = re.compile(r"(午前|午後|朝|昼|夕方|夜)?\s*(\d{1,2})\s*[:時]\s*(\d{1,2})?\s*分?")
_DEADLINE = re.compile(r"まで|期限|締切|締め切り|deadline|due", re.I)
_EVENT_WORD = re.compile(
    r"集合|会議|打合せ|打ち合わせ|予約|面接|試験|塾|病院|来て|行く|参加|開催|開始|出発|到着|"
    r"meeting|appointment|class|exam", re.I)


def _resolve_date(text: str, base: datetime) -> tuple[datetime | None, str | None]:
    """Best-effort date from Japanese expressions, relative to ``base``."""
    m = _EXPLICIT_DATE.search(text)
    if m:
        year = int(m.group(1)) if m.group(1) else base.year
        try:
            d = base.replace(year=year, month=int(m.group(2)), day=int(m.group(3)))
        except ValueError:
            return None, None
        if not m.group(1) and d.date() < base.date() - timedelta(days=30):
            d = d.replace(year=year + 1)  # "1月5日" said in December means next year
        return d, m.group(0)
    for pattern, delta, label in _RELATIVE:
        if pattern.search(text):
            return base + timedelta(days=delta), label
    m = _WEEKDAY.search(text)
    if m:
        target = _WEEKDAYS[m.group(2)]
        delta = (target - base.weekday()) % 7
        if m.group(1) == "来週":
            delta += 7 if delta == 0 or base.weekday() >= target else 0
            if delta < 7 and base.weekday() < target:
                delta += 7
        elif delta == 0:
            delta = 7  # "金曜" said on Friday usually means next Friday
        return base + timedelta(days=delta), m.group(0)
    m = _SLASH_DATE.search(text)
    if m:
        try:
            d = base.replace(month=int(m.group(1)), day=int(m.group(2)))
        except ValueError:
            return None, None
        if d.date() < base.date() - timedelta(days=30):
            d = d.replace(year=base.year + 1)
        return d, m.group(0)
    return None, None


def _resolve_time(text: str) -> tuple[int, int] | None:
    m = _TIME.search(text)
    if not m:
        return None
    hour, minute = int(m.group(2)), int(m.group(3) or 0)
    if hour > 29 or minute > 59:
        return None
    period = m.group(1) or ""
    if period in ("午後", "夕方", "夜") and hour < 12:
        hour += 12
    if hour >= 24:  # 25時 = 01:00 next day; keep as-is would break ISO, normalise
        hour -= 24
    return hour, minute


def extract_schedule(messages: list[dict], *, limit: int = 20,
                     now: datetime | None = None) -> dict:
    """Schedule/deadline candidates from recent incoming messages.

    Resolves 今日/明日/明後日/来週◯曜/M月D日 and H時M分/H:MM against each
    message's own timestamp (falling back to ``now``), so "明日10時" sent
    yesterday resolves to today. Candidates are for review (e.g. TimeTree
    registration) — nothing is registered automatically.
    """
    now = now or datetime.now().astimezone()
    out = []
    for m in messages:
        if not isinstance(m, dict) or m.get("from_me") or m.get("unsent"):
            continue
        text = str(m.get("text") or "")
        if not text:
            continue
        base = now
        if _ms(m):
            base = datetime.fromtimestamp(_ms(m) / 1000).astimezone()
        date, date_expr = _resolve_date(text, base)
        time_ = _resolve_time(text)
        is_deadline = bool(_DEADLINE.search(text))
        is_event = bool(_EVENT_WORD.search(text))
        if date is None and not (time_ and (is_deadline or is_event)):
            continue
        when = None
        if date is not None:
            when = date.replace(hour=time_[0] if time_ else 0,
                                minute=time_[1] if time_ else 0,
                                second=0, microsecond=0)
        confidence = "high" if date and time_ else "medium" if date else "low"
        out.append({
            "id": m.get("id"), "chat_id": m.get("chat_id"),
            "chat_name": m.get("chat_name"), "sender": m.get("sender_name"),
            "message_time": m.get("time"), "preview": _preview(text),
            "kind": "deadline" if is_deadline else "event",
            "date_expr": date_expr,
            "resolved_at": when.isoformat(timespec="minutes") if when else None,
            "has_time": bool(time_),
            "confidence": confidence,
            "_sort": when.timestamp() if when else float("inf"),
        })
    out.sort(key=lambda c: c["_sort"])
    for c in out:
        del c["_sort"]
    return {
        "candidates": out[:limit],
        "total_candidates": len(out),
        "truncated": len(out) > limit,
        "marks_read": False,
        "note": "Heuristic extraction for review (e.g. TimeTree candidates). "
                "Confirm date/time with the user before registering anything.",
    }


# -- reminders ------------------------------------------------------------------

_REMINDER = re.compile(
    r"までに|期限|締切|締め切り|忘れず|忘れないで|お願いします|お願いね|"
    r"提出|支払|振込|予約して|買ってきて|持ってきて|deadline|don't forget|please (send|pay|submit)",
    re.I)


def reminders(messages: list[dict], *, limit: int = 20,
              now: datetime | None = None) -> dict:
    """Action/deadline-flavoured incoming messages ("明日までに" etc.).

    A focused subset of extract_schedule + request wording, each with the
    resolved due date when one could be parsed.
    """
    now = now or datetime.now().astimezone()
    hits = []
    for m in messages:
        if not isinstance(m, dict) or m.get("from_me") or m.get("unsent"):
            continue
        text = str(m.get("text") or "")
        if not _REMINDER.search(text):
            continue
        base = datetime.fromtimestamp(_ms(m) / 1000).astimezone() if _ms(m) else now
        date, date_expr = _resolve_date(text, base)
        time_ = _resolve_time(text)
        due = None
        if date is not None:
            due = date.replace(hour=time_[0] if time_ else 23,
                               minute=time_[1] if time_ else 59,
                               second=0, microsecond=0)
        score, reasons = score_message(m)
        hits.append({
            "id": m.get("id"), "chat_id": m.get("chat_id"),
            "chat_name": m.get("chat_name"), "sender": m.get("sender_name"),
            "message_time": m.get("time"), "preview": _preview(text),
            "due_expr": date_expr,
            "due_at": due.isoformat(timespec="minutes") if due else None,
            "overdue": bool(due and due < now),
            "score": score, "reasons": reasons,
            "_sort": due.timestamp() if due else float("inf"),
        })
    hits.sort(key=lambda h: h["_sort"])
    for h in hits:
        del h["_sort"]
    return {
        "reminders": hits[:limit],
        "total": len(hits),
        "truncated": len(hits) > limit,
        "marks_read": False,
        "note": "Heuristic reminder candidates; confirm before acting.",
    }


# -- unanswered / reply-overdue ---------------------------------------------------


def _parse_iso(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def unanswered(chats: list[dict], *, min_age_hours: float = 4, limit: int = 20,
               now: datetime | None = None) -> dict:
    """Chats whose last message is from someone else and getting old.

    From ``client.chats_to_list`` output. A chat counts when the last
    message is not mine and at least ``min_age_hours`` old; unread chats
    and important-looking previews rank higher. Marks nothing read.
    """
    now = now or datetime.now().astimezone()
    out = []
    for c in chats:
        if not isinstance(c, dict):
            continue
        last = c.get("last_message") or {}
        if last.get("from_me"):
            continue
        at = _parse_iso(last.get("time"))
        if at is None:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=now.tzinfo)
        age_h = (now - at).total_seconds() / 3600
        if age_h < min_age_hours:
            continue
        score, reasons = score_message(
            {"text": last.get("text"), "chat_name": c.get("name")})
        out.append({
            "chat_id": c.get("chat_id"), "chat_name": c.get("name"),
            "unread": c.get("unread") or 0,
            "last_sender": last.get("sender_name"),
            "last_time": last.get("time"),
            "age_hours": round(age_h, 1),
            "last_preview": _preview(last.get("text")),
            "score": score, "reasons": reasons,
        })
    out.sort(key=lambda h: (h["score"], h["unread"], h["age_hours"]), reverse=True)
    return {
        "unanswered_chats": len(out),
        "chats": out[:limit],
        "truncated": len(out) > limit,
        "min_age_hours": min_age_hours,
        "marks_read": False,
        "note": "Last message is from the other side and ageing. "
                "Use line_reply_context to prepare a reply.",
    }
