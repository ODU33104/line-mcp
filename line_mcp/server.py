"""MCP server exposing a personal LINE account.

Transport: stdio. Run with `line-mcp serve` (or `python -m line_mcp serve`).
Requires a prior `line-mcp login` (QR scan on your phone) — or use the
line_login_start / line_login_status tools from the MCP client.
"""

from __future__ import annotations

import base64
import collections
import functools
import os
import threading
import time

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent, ToolAnnotations

from . import app_ui as AU
from . import client as C
from . import insights as I
from . import notes as N
from . import outbox as O
from . import smart as SM
from . import store as S

mcp = FastMCP(
    "line-personal",
    instructions=(
        "Unofficial bridge to the user's personal LINE account (companion device; "
        "the phone stays logged in). Chats are addressed by chat_id from line_chats "
        "(a contact's mid doubles as the chat_id of the 1:1 chat). "
        "Messages are E2EE-decrypted when possible. Sending, reacting, unsending and "
        "marking read act as the user and are visible to others: only do them when "
        "the user explicitly approved the exact action. Keep request volumes human-like. "
        "If a tool says the session expired, use line_login_start."
    ),
)

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
LOCAL_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
SEND = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)
MARK = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True)

# Outgoing actions per minute (sends, reactions, unsends). A runaway agent loop
# spamming as the user is the fastest way to get an unofficial client banned.
def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    """Parse an int env var without crashing the server on a typo."""
    try:
        return max(lo, min(hi, int(float(os.environ.get(name) or default))))
    except (TypeError, ValueError):
        return default


MAX_SENDS_PER_MIN = _env_int("LINE_MAX_SENDS_PER_MIN", 10, 1, 60)
# After LINE says EXCESSIVE_ACCESS / ABUSE_BLOCK, stop all outgoing actions
# for a while instead of retrying into a longer restriction.
ABUSE_COOLDOWN_SECONDS = _env_int("LINE_ABUSE_COOLDOWN_SECONDS", 900, 60, 86400)
_sends: collections.deque = collections.deque()
_sends_lock = threading.Lock()
_blocked_until = 0.0


def _trip_abuse_cooldown() -> None:
    global _blocked_until
    with _sends_lock:
        _blocked_until = max(_blocked_until, time.monotonic() + ABUSE_COOLDOWN_SECONDS)


def _send_guard() -> None:
    now = time.monotonic()
    with _sends_lock:
        if now < _blocked_until:
            wait = int(_blocked_until - now) + 1
            raise RuntimeError(
                "LINEからのアクセス制限の兆候があったため、送信系の操作を一時停止しています"
                f"（あと約{wait}秒）。アカウント保護のため、しばらく待ってから"
                "1回だけ試してください。 / Outgoing actions are paused after a LINE "
                f"rate-limit/abuse signal; retry once in ~{wait}s."
            )
        while _sends and now - _sends[0] > 60:
            _sends.popleft()
        if len(_sends) >= MAX_SENDS_PER_MIN:
            wait = int(60 - (now - _sends[0])) + 1
            raise RuntimeError(
                f"Safety limit: at most {MAX_SENDS_PER_MIN} outgoing actions per minute "
                f"(LINE_MAX_SENDS_PER_MIN). Try again in ~{wait}s."
            )
        _sends.append(now)


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def _friendly_errors(fn):
    """Turn okline's low-level failures into actionable messages."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        from okline.exceptions import LineApiError, LineAuthError
        from okline.hmac_signer import HmacSignerError

        try:
            return fn(*args, **kwargs)
        except LineAuthError as exc:
            C.reset_api()  # next call reloads the session file
            raise RuntimeError(
                f"LINE rejected the session ({exc}). It may have expired or been logged "
                "out from the phone — log in again with line_login_start (or `line-mcp login`)."
            ) from exc
        except HmacSignerError as exc:
            C.reset_api()
            raise RuntimeError(
                f"{str(exc).rstrip('.')}. The server needs Node.js 18+; if it is installed but not on the "
                "MCP client's PATH, set LINE_NODE=/path/to/node in the server's env."
            ) from exc
        except LineApiError as exc:
            if exc.code in (4, 35):  # EXCESSIVE_ACCESS / ABUSE_BLOCK
                _trip_abuse_cooldown()
                raise RuntimeError(
                    "LINEからアクセス制限の応答がありました（EXCESSIVE_ACCESS/ABUSE_BLOCK）。"
                    "アカウント制限を避けるため、送信系の操作を一時停止します。"
                    "しばらく待ってから、まず読み取り（line_whoami）で状態を確認してください。"
                    f" / LINE rate-limited this client ({exc}); outgoing actions are "
                    f"paused for ~{ABUSE_COOLDOWN_SECONDS}s. Do not retry in a loop."
                ) from exc
            if exc.code == 32 and "sticker" in str(exc).lower():  # "not owned by the user"
                raise RuntimeError(
                    "LINE only lets you send stickers you own (bought or downloaded "
                    "free packs) — pick a sticker from a pack in your collection."
                ) from exc
            raise

    return wrapper


def tool(annotations: ToolAnnotations, *, guard: bool = False, meta: dict | None = None):
    """Register a sync function as an MCP tool that runs in a worker thread, so
    a slow call (search, history sync, waiting) never blocks the others."""

    def deco(fn):
        safe = _friendly_errors(fn)

        @functools.wraps(fn)
        async def runner(*args, **kwargs):
            if guard:
                _send_guard()
            return await anyio.to_thread.run_sync(functools.partial(safe, *args, **kwargs))

        runner.sync = safe  # direct (blocking) access for scripts/tests
        mcp.tool(annotations=annotations, meta=meta)(runner)
        return runner

    return deco


def _sent(result) -> dict:
    """Compact send result (the raw Message can carry large sealed chunks)."""
    if isinstance(result, dict):
        return {"sent": True, "message_id": result.get("id"), "created_ms": result.get("createdTime")}
    return {"sent": True, "result": result}


def _local_file(path: str) -> str:
    path = os.path.expanduser(str(path or "").strip())
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(f"no such file: {path or '(empty)'}")
    return path


def _require_chat(chat_id: str) -> str:
    chat_id = str(chat_id or "").strip()
    if not chat_id:
        raise ValueError("chat_id must not be empty — get one from line_chats first")
    return chat_id


def _require_id(value: str, label: str = "message_id") -> str:
    value = str(value or "").strip()
    if not value.isdigit():
        raise ValueError(f"{label} must be numeric (got {value!r})")
    return value


# -- account ----------------------------------------------------------------------


@tool(READ)
def line_whoami() -> dict:
    """Return the logged-in LINE profile (mid, display name), whether E2EE decryption is available, and the local store / live-sync status."""
    api = C.get_api()
    p = api.get_profile()
    out = {
        "mid": p.get("mid"),
        "displayName": p.get("displayName"),
        "e2ee_ready": bool(api.e2ee and api.e2ee.is_ready()),
        **S.sync_status(),
    }
    st = S.get_store()
    if st:
        out["stored"] = st.stats()
    return out


_login: "object | None" = None


@tool(LOCAL_WRITE)
def line_login_start():
    """Start a LINE QR login (e.g. when the session expired) and return the QR code image. The user scans it with LINE on their phone (Home → QR scanner) and approves; then call line_login_status to get the PIN they must type on the phone, and again until state is 'done'. QR codes refresh automatically for 10 minutes."""
    from .login import LoginFlow

    global _login
    if _login is not None and _login.running() and _login.state != "done":
        flow = _login
    else:
        flow = LoginFlow(timeout=600)
        flow.start()
        _login = flow
    deadline = time.monotonic() + 30
    while not flow.qr_png and flow.state not in ("failed", "done") and time.monotonic() < deadline:
        time.sleep(0.3)
    if not flow.qr_png:
        return [TextContent(type="text", text=f"Login could not start: {flow.status()}")]
    return [
        TextContent(
            type="text",
            text="Scan this QR code with LINE on your phone (Home → QR scanner) and approve. "
            "Then call line_login_status for the PIN. It expires in ~2–3 minutes; "
            "call line_login_start again for the current one.",
        ),
        ImageContent(type="image", data=base64.b64encode(flow.qr_png).decode("ascii"), mimeType="image/png"),
    ]


@tool(READ)
def line_login_status() -> dict:
    """Progress of the login started with line_login_start: waiting_for_scan, waiting_for_pin (includes the PIN to type on the phone), done, or failed."""
    if _login is None:
        return {"state": "not_started", "hint": "call line_login_start"}
    if _login.state == "done":
        S.start_live_sync()
    return _login.status()


# -- chats & messages --------------------------------------------------------------


@tool(READ)
def line_chats(limit: int = 30, unread_only: bool = False) -> list[dict]:
    """List recent chats (newest first): chat_id, resolved name, unread count and a last-message preview. Use chat_id with line_read/line_send. unread_only=true returns only chats with unread messages (does not mark anything read)."""
    chats = C.chats_to_list(C.get_api(), limit=_clamp(limit, 1, 100))
    return [c for c in chats if c.get("unread")] if unread_only else chats


@tool(READ)
def line_read(chat_id: str, count: int = 20, before_message_id: str = "") -> list[dict]:
    """Read messages from a chat (E2EE-decrypted), oldest first, with sender names. To scroll back, pass the id of the oldest message you have as before_message_id to get the page before it. Image messages have has_image=true — fetch them with line_get_image(message_id, chat_id)."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    msgs = C.read_messages(api, chat_id, _clamp(count, 1, 200), before_message_id or None)
    return C.messages_to_dicts(api, msgs)


@tool(READ)
def line_get_chat(chat_id: str) -> dict:
    """Get info about a chat: id, name, kind, unread count, last message id/time."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    box = C.find_box(api, chat_id)
    if not box:
        return {"error": "chat not found"}
    return C.box_to_dict(box)


@tool(READ)
def line_contact_chats(contact_id: str) -> dict:
    """Find the 1:1 chat with a contact (contact_id is their user mid). Note: group membership is not looked up, so only the direct chat is returned."""
    api = C.get_api()
    box = C.find_box(api, contact_id)
    if not box:
        return {"error": "no direct chat found with this contact"}
    return C.box_to_dict(box)


@tool(READ)
def line_last_interaction(contact_id: str) -> dict:
    """Get the most recent message in the 1:1 chat with a contact."""
    api = C.get_api()
    msgs = C.messages_to_dicts(api, C.read_messages(api, contact_id, 1))
    if not msgs:
        return {"error": "no messages found"}
    return msgs[-1]


@tool(READ)
def line_message_context(chat_id: str, message_id: str, before: int = 5, after: int = 5) -> dict:
    """Get the messages surrounding a specific message (for context). Reads up to 300 recent messages."""
    api = C.get_api()
    ctx = C.message_context(
        api, C.my_mid(api), chat_id, message_id,
        before=_clamp(before, 0, 50), after=_clamp(after, 0, 50),
    )
    if ctx is None:
        return {"error": "message not found in the last 300 messages of this chat"}
    return ctx


_warmed = False


@tool(READ)
def line_search_messages(query: str, chat_id: str = "", limit: int = 50) -> list:
    """Case-insensitive substring search (works for Thai/Japanese/…) over every message stored locally — everything read, synced (line_sync_history) or received live since the server started — newest first, with chat_id and chat_name. The first search per session also scans the 20 most recent chats. Pass chat_id to search one chat."""
    global _warmed
    query = query.strip()
    if not query:
        raise ValueError("query must not be empty")
    api = C.get_api()
    limit = _clamp(limit, 1, 200)
    store = S.get_store()
    if store is None:  # store disabled: live scan of recent chats only
        return C.search_messages(api, C.my_mid(api), query, max_results=limit)
    if not _warmed:
        C.ingest_recent(api, per_chat=30, chat_limit=20)
        _warmed = True
    if chat_id:
        C.messages_to_dicts(api, C.read_messages(api, chat_id, 50))  # freshen that chat
    hits = store.search(query, chat_id=chat_id or None, limit=limit)
    for h in hits:
        h["chat_name"] = C.resolve_chat_name(h["chat_id"])
    return hits


@tool(READ)
def line_sync_history(chat_id: str, max_messages: int = 300) -> dict:
    """Page back through a chat's history (up to max_messages, max 2000) and store it locally so line_search_messages covers it. Returns how many messages were stored and how far back they go."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    if S.get_store() is None:
        raise RuntimeError("the local store is disabled (LINE_MCP_STORE=off)")
    target = _clamp(max_messages, 1, 2000)
    page = C.messages_to_dicts(api, C.read_messages(api, chat_id, min(100, target)))
    total = len(page)
    oldest = page[0] if page else None
    while oldest and total < target:
        older = C.messages_to_dicts(api, C.read_messages(api, chat_id, min(100, target - total), oldest["id"]))
        if not older:
            break
        total += len(older)
        oldest = older[0]
    return {
        "chat_id": chat_id,
        "chat_name": C.resolve_chat_name(chat_id),
        "stored": total,
        "oldest_time": oldest["time"] if oldest else None,
        "reached_beginning": total < target,
    }


@tool(READ)
def line_new_messages(since_minutes: int = 60, chat_id: str = "", include_mine: bool = False, limit: int = 100) -> list:
    """Messages that arrived in the last since_minutes (from the live sync + local store), oldest first, across all chats or one chat_id. By default only messages from other people."""
    store = S.get_store()
    if store is None:
        raise RuntimeError("the local store is disabled (LINE_MCP_STORE=off)")
    S.start_live_sync()
    since_ms = int((time.time() - _clamp(since_minutes, 1, 60 * 24 * 30) * 60) * 1000)
    hits = store.since(since_ms, chat_id=chat_id or None, include_mine=include_mine, limit=_clamp(limit, 1, 500))
    for h in hits:
        h["chat_name"] = C.resolve_chat_name(h["chat_id"])
    return hits


def _recent_from_store(since_minutes: int, include_mine: bool, cap: int = 500) -> tuple[list, bool]:
    """Recent stored messages (oldest first) + whether the cap was hit."""
    store = S.get_store()
    if store is None:
        raise RuntimeError("the local store is disabled (LINE_MCP_STORE=off)")
    S.start_live_sync()
    since_ms = int((time.time() - _clamp(since_minutes, 1, 60 * 24 * 30) * 60) * 1000)
    hits = store.since(since_ms, include_mine=include_mine, limit=cap)
    for h in hits:
        h["chat_name"] = C.resolve_chat_name(h["chat_id"])
    return hits, len(hits) >= cap


@tool(READ)
def line_unread_summary(limit: int = 20) -> dict:
    """One-glance unread summary: how many chats/messages are unread, and per chat the count, last sender, time and preview, most unread first. For periodic checks; marks nothing read."""
    chats = C.chats_to_list(C.get_api(), limit=100)
    return I.unread_summary(chats, limit=_clamp(limit, 1, 100))


@mcp.resource(
    AU.DASHBOARD_URI,
    name="line-dashboard",
    title="LINE司令塔",
    description="LINE-style phone dashboard (MCP Apps / SEP-1865). Rendered by "
    "hosts supporting io.modelcontextprotocol/ui; other hosts ignore it.",
    mime_type=AU.DASHBOARD_MIME,
    meta=AU.DASHBOARD_RESOURCE_META,
)
def line_dashboard_ui() -> str:
    """The bundled MCP Apps UI document. Self-contained HTML, no external
    resources; it talks to the host over postMessage and calls this server's
    tools (reads never mark read; sends need preview + explicit approval)."""
    return AU.DASHBOARD_HTML


@tool(READ, meta=AU.DASHBOARD_TOOL_META)
def line_dashboard(chat_limit: int = 30, important_since_minutes: int = 1440) -> dict:
    """Open the LINE dashboard: unread summary, likely-important messages and recent chats in one result. On MCP Apps hosts (io.modelcontextprotocol/ui) this renders as a LINE-style phone UI inside the chat — nothing to build or host; the user can read chats and reply there (preview + explicit approval before any send). On other hosts the same data returns as structured/text. Marks nothing read."""
    chats = C.chats_to_list(C.get_api(), limit=100)
    out: dict = {
        "unread": I.unread_summary(chats, limit=20),
        "chats": chats[: _clamp(chat_limit, 1, 100)],
        "marks_read": False,
    }
    try:
        hits, capped = _recent_from_store(important_since_minutes, include_mine=False)
        important = I.important(hits, limit=20, min_score=2)
        important["since_minutes"] = _clamp(important_since_minutes, 1, 60 * 24 * 30)
        important["scan_capped"] = capped
        out["important"] = important
    except Exception as exc:  # store disabled etc: dashboard still useful
        out["important"] = {"candidates": [], "total_candidates": 0, "marks_read": False}
        out["important_error"] = str(exc)
    return out


@tool(READ)
def line_digest(since_minutes: int = 720, samples_per_chat: int = 3, include_mine: bool = False) -> dict:
    """Digest of recent messages grouped by chat (count, senders, newest samples), for a morning/periodic summary without dumping every message. From the live sync + local store; marks nothing read. Open a chat with line_read for full text."""
    hits, capped = _recent_from_store(since_minutes, include_mine)
    out = I.digest(hits, samples_per_chat=_clamp(samples_per_chat, 1, 10))
    out["since_minutes"] = _clamp(since_minutes, 1, 60 * 24 * 30)
    out["scan_capped"] = capped
    return out


@tool(READ)
def line_important(since_minutes: int = 1440, limit: int = 20, min_score: int = 2) -> dict:
    """Likely-important incoming messages from the last since_minutes, ranked by a transparent keyword heuristic (urgent/deadline/reply/schedule/question/money/change, Japanese + English) with the reasons for each hit. Candidates, not a verdict; marks nothing read."""
    hits, capped = _recent_from_store(since_minutes, include_mine=False)
    out = I.important(hits, limit=_clamp(limit, 1, 100), min_score=_clamp(min_score, 1, 10))
    out["since_minutes"] = _clamp(since_minutes, 1, 60 * 24 * 30)
    out["scan_capped"] = capped
    return out


@tool(READ)
def line_reply_context(chat_id: str, count: int = 30) -> dict:
    """Material for drafting a reply to a chat: recent thread, the unanswered incoming tail, open questions/requests, any saved contact note, and suggested reply angles. No reply text is generated or sent here — draft candidates, show them to the user, send only with explicit approval. Marks nothing read."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    msgs = C.messages_to_dicts(api, C.read_messages(api, chat_id, _clamp(count, 1, 100)))
    note = N.get(chat_id)
    return SM.reply_context(
        msgs, chat_id=chat_id, chat_name=C.resolve_chat_name(chat_id),
        contact_note=note.get("note") if note.get("found") else None)


@tool(READ)
def line_extract_schedule(since_minutes: int = 4320, limit: int = 20) -> dict:
    """Schedule/deadline candidates from recent incoming messages: resolves 今日/明日/明後日/来週◯曜/M月D日 and H時M分/H:MM against each message's timestamp, with kind (event/deadline) and confidence. For review before registering in a calendar (e.g. TimeTree); nothing is registered automatically. Marks nothing read."""
    hits, capped = _recent_from_store(since_minutes, include_mine=False)
    out = SM.extract_schedule(hits, limit=_clamp(limit, 1, 100))
    out["since_minutes"] = _clamp(since_minutes, 1, 60 * 24 * 30)
    out["scan_capped"] = capped
    return out


@tool(READ)
def line_reminders(since_minutes: int = 4320, limit: int = 20) -> dict:
    """Reminder candidates: incoming messages with deadline/action wording (明日までに, 期限, 忘れず, 提出, 支払…), each with the resolved due date when parseable and an overdue flag, soonest due first. Heuristic; marks nothing read."""
    hits, capped = _recent_from_store(since_minutes, include_mine=False)
    out = SM.reminders(hits, limit=_clamp(limit, 1, 100))
    out["since_minutes"] = _clamp(since_minutes, 1, 60 * 24 * 30)
    out["scan_capped"] = capped
    return out


@tool(READ)
def line_unanswered(min_age_hours: int = 4, limit: int = 20) -> dict:
    """Reply-overdue warning: chats whose last message is from someone else and at least min_age_hours old, ranked by importance score, unread count and age. For catching 既読スルー/返信漏れ; marks nothing read."""
    chats = C.chats_to_list(C.get_api(), limit=100)
    return SM.unanswered(chats, min_age_hours=_clamp(min_age_hours, 0, 24 * 30),
                         limit=_clamp(limit, 1, 100))


# -- contact notes (local only) -------------------------------------------------


@tool(LOCAL_WRITE)
def line_note_save(contact_key: str, note: str, name: str = "") -> dict:
    """Save a private local note about a contact/chat (who they are, what matters), keyed by mid/chat_id or a name. Stored only on this machine (mode 600), never sent to LINE. Surfaced by line_reply_context."""
    return N.save(contact_key, note, name)


@tool(READ)
def line_note_get(contact_key: str) -> dict:
    """Get the saved local note for a contact/chat key, if any."""
    return N.get(contact_key)


@tool(READ)
def line_note_list() -> list[dict]:
    """List all saved local contact notes."""
    return N.list_all()


@tool(LOCAL_WRITE)
def line_note_delete(contact_key: str) -> dict:
    """Delete a saved local contact note."""
    return N.delete(contact_key)


@tool(READ)
def line_wait_for_message(timeout_seconds: int = 60, chat_id: str = "") -> list:
    """Wait (up to timeout_seconds, max 600) for the next incoming message — in any chat, or only chat_id — and return it. Returns [] on timeout. Uses the live operation stream."""
    store = S.get_store()
    if store is None:
        raise RuntimeError("the local store is disabled (LINE_MCP_STORE=off)")
    S.start_live_sync()
    # Baseline on the newest stored message (server timestamps), not the local
    # clock, so clock skew can't hide a new message.
    after_ms = store.max_created_ms() or int(time.time() * 1000)
    hits = store.wait_new(after_ms, chat_id=chat_id or None, timeout=_clamp(timeout_seconds, 1, 600))
    for h in hits:
        h["chat_name"] = C.resolve_chat_name(h["chat_id"])
    return hits


@tool(READ)
def line_read_receipts(chat_id: str, message_id: str = "") -> dict:
    """Who has read a chat and up to which message/time. With message_id, also says whether each person has read that message (read_by)."""
    return C.read_receipts(C.get_api(), _require_chat(chat_id), message_id or None)


# -- media ---------------------------------------------------------------------------


@tool(READ)
def line_get_image(message_id: str, chat_id: str = ""):
    """Download an image message and return the image itself (end-to-end-encrypted images are decrypted). Get message_id and chat_id from line_read (messages with has_image=true)."""
    api = C.get_api()
    data, mime = C.download_image(api, message_id, chat_id or None)
    if not mime.startswith("image/"):
        raise ValueError(
            f"message {message_id} did not download as an image ({mime}, {len(data)} bytes); "
            "try line_download_media."
        )
    return ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType=mime)


@tool(LOCAL_WRITE)
def line_download_media(message_id: str, chat_id: str = "", save_dir: str = "", file_name: str = "") -> dict:
    """Download a media message (image/video/voice/file; E2EE media is decrypted) to disk and return the local path, mime type and size. Pass the chat_id it came from so its metadata can be found."""
    api = C.get_api()
    return C.download_media_to_file(api, message_id, save_dir or None, file_name or None, chat_id or None)


# -- contacts & groups -----------------------------------------------------------


@tool(READ)
def line_find_contact(name: str, limit: int = 20) -> list[dict]:
    """Find contacts by name substring (case-insensitive; matches your nickname for them or their display name). Returns mid + displayName (mid doubles as chat_id for DMs)."""
    needle = str(name or "").lower().strip()
    if not needle:
        raise ValueError("name must not be empty")
    limit = _clamp(limit, 1, 100)

    def matches(contacts: dict) -> list[dict]:
        return [{"mid": mid, "displayName": dn} for mid, dn in contacts.items()
                if needle in dn.lower()][:limit]

    hits = matches(C._name_cache()[0])
    return hits or matches(C._name_cache(refresh=True)[0])  # maybe a brand-new contact


@tool(READ)
def line_groups() -> list[dict]:
    """List the LINE groups you are a member of: chat_id and name."""
    _, groups = C._name_cache()
    return [{"chat_id": gid, "name": name} for gid, name in groups.items()]


@tool(READ)
def line_group_members(chat_id: str) -> dict:
    """List a group's members (mid + name, including people who aren't your friends) and pending invitees."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    res = api.get_chats([chat_id], with_members=True, with_invitees=True)
    chats = res.get("chats") if isinstance(res, dict) else None
    if not chats:
        return {"error": "group not found"}
    extra = (chats[0].get("extra") or {}).get("groupExtra") or {}
    members = list((extra.get("memberMids") or {}).keys())
    invitees = list((extra.get("inviteeMids") or {}).keys())
    names = C.names_for(api, members + invitees)
    me = C.my_mid(api)
    if me in members and not names.get(me):
        try:
            names[me] = api.get_profile().get("displayName")
        except Exception:
            pass
    return {
        "chat_id": chat_id,
        "name": chats[0].get("chatName"),
        "members": [{"mid": m, "name": names.get(m), "is_me": m == me} for m in members],
        "invitees": [{"mid": m, "name": names.get(m)} for m in invitees],
    }


# -- preview / scheduled sends / templates -------------------------------------
#
# Scheduled sends wait in a local queue (mode 600) and go out through the
# same guarded path as line_send. They only fire while this server is
# running (background thread below) or when `line-mcp outbox run-due` runs;
# nothing is sent while the machine/server is off.


def _guarded_send(chat_id: str, text: str) -> dict:
    _send_guard()
    return _sent(C.get_api().send_text(chat_id, text))


_scheduler_started = False


def start_scheduler() -> None:
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    def loop() -> None:
        while True:
            time.sleep(30)
            try:
                if O.due_items():
                    _friendly_errors(lambda: O.run_due(_guarded_send))()
            except Exception:
                pass  # failures are recorded on the item; never crash the server

    threading.Thread(name="line-mcp-outbox", daemon=True, target=loop).start()


@tool(READ)
def line_preview_send(chat_id: str, text: str) -> dict:
    """Preview a send without sending: resolved destination name, exact text, length and warnings (empty/long/URL). Show this to the user before asking approval for line_send."""
    chat_id = _require_chat(chat_id)
    return O.preview(chat_id, C.resolve_chat_name(chat_id), text)


@tool(LOCAL_WRITE)
def line_schedule_send(chat_id: str, text: str, send_at: str = "", delay_minutes: int = 0) -> dict:
    """Schedule a text message for later (send_at ISO 8601, or delay_minutes; max 30 days). Stored locally (mode 600) and sent through the same safety guard as line_send — but only while this server is running or `line-mcp outbox run-due` is run; if the machine is off at the due time it sends late, not on time. Only schedule with the user's explicit approval of the exact text, destination and time."""
    chat_id = _require_chat(chat_id)
    if not str(text or "").strip():
        raise ValueError("text must not be empty")
    send_at_ms = O.parse_send_at(send_at, delay_minutes)
    start_scheduler()
    item = O.schedule(chat_id, text, send_at_ms, chat_name=C.resolve_chat_name(chat_id))
    return {**item, "note": "Sends only while the line-mcp server is running "
            "(or via `line-mcp outbox run-due`). Cancel with line_scheduled_cancel."}


@tool(READ)
def line_scheduled_list(status: str = "") -> list[dict]:
    """List scheduled sends (pending/sent/cancelled/failed), soonest first. Pass status to filter."""
    return O.list_items(status.strip())


@tool(LOCAL_WRITE)
def line_scheduled_cancel(item_id: str) -> dict:
    """Cancel a pending scheduled send by its id (from line_schedule_send / line_scheduled_list)."""
    return O.cancel(str(item_id or "").strip())


@tool(SEND, guard=False)
def line_scheduled_run_due() -> dict:
    """Send every scheduled message whose time has come, now, through the same rate-limit/abuse guard as line_send. Stops at the first failure. Normally the server's background thread does this every 30s."""
    return O.run_due(_guarded_send)


@tool(LOCAL_WRITE)
def line_template_save(name: str, text: str) -> dict:
    """Save a reusable message template locally (mode 600). Use {placeholder} for variables filled in at send time, e.g. "お疲れさまです。{date}の{time}に集合お願いします"."""
    return O.template_save(name, text)


@tool(READ)
def line_template_list() -> list[dict]:
    """List saved message templates with their placeholders."""
    return O.template_list()


@tool(LOCAL_WRITE)
def line_template_delete(name: str) -> dict:
    """Delete a saved message template by name."""
    return O.template_delete(str(name or "").strip())


@tool(SEND, guard=True)
def line_send_template(chat_id: str, name: str, variables: dict | None = None) -> dict:
    """Send a saved template as the user, filling {placeholders} from variables. Preview the rendered text (line_preview_send) and only call with the user's explicit approval."""
    chat_id = _require_chat(chat_id)
    text = O.template_render(str(name or "").strip(), variables or {})
    return {**_sent(C.get_api().send_text(chat_id, text)), "template": name, "text": text}


# -- acting as the user (sends) ---------------------------------------------------


@tool(SEND, guard=True)
def line_send(chat_id: str, text: str, reply_to_message_id: str = "") -> dict:
    """Send a text message to a chat as the user (optionally as a reply to a message id). Only call with the user's explicit approval of the exact text."""
    chat_id = _require_chat(chat_id)
    if not str(text or "").strip():
        raise ValueError("text must not be empty")
    api = C.get_api()
    if reply_to_message_id:
        return _sent(api.reply_text(chat_id, text, _require_id(reply_to_message_id, "reply_to_message_id")))
    return _sent(api.send_text(chat_id, text))


@tool(SEND, guard=True)
def line_send_file(chat_id: str, file_path: str, duration_ms: int = 0) -> dict:
    """Send a local file to a chat as the user. Images (jpg/png/gif/webp) are sent as photos, videos as videos (pass duration_ms), anything else as a file attachment. file_path is on the machine running the server. Only call with the user's explicit approval."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    path = _local_file(file_path)
    kind = C.media_kind(path)
    if kind == "image":
        res = api.send_image(chat_id, path)
    elif kind == "video":
        res = api.send_video(chat_id, path, duration_ms=max(0, int(duration_ms)))
    else:
        res = api.send_file(chat_id, path)
    return {**_sent(res), "sent_as": kind}


@tool(SEND, guard=True)
def line_send_voice(chat_id: str, audio_path: str, duration_ms: int = 0) -> dict:
    """Send an audio file (m4a/aac recommended) as a LINE voice message as the user. Pass duration_ms so LINE shows the right length. audio_path is on the machine running the server. Only call with the user's explicit approval."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    return _sent(api.send_audio(chat_id, _local_file(audio_path), duration_ms=max(0, int(duration_ms))))


@tool(SEND, guard=True)
def line_send_sticker(chat_id: str, package_id: str, sticker_id: str) -> dict:
    """Send a LINE sticker to a chat as the user. The user must own the sticker pack; package_id/sticker_id come from the 'sticker' field in line_read (e.g. a sticker the user sent before). Only call with the user's explicit approval."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    return _sent(api.send_sticker(chat_id, _require_id(package_id, "package_id"),
                                   _require_id(sticker_id, "sticker_id")))


@tool(SEND, guard=True)
def line_react(message_id: str, reaction: str = "nice") -> dict:
    """React to a message as the user. reaction: nice (👍), love (❤️), fun (😆), amazing (😮), sad (😢), omg (😱). Visible to the chat. Only call with the user's explicit approval."""
    key = reaction.strip().lower()
    if key not in C.REACTIONS:
        raise ValueError(f"reaction must be one of {', '.join(C.REACTIONS)}")
    message_id = _require_id(message_id)
    C.get_api().react(message_id, C.REACTIONS[key])
    return {"reacted": True, "message_id": message_id, "reaction": key}


@tool(SEND, guard=True)
def line_unreact(message_id: str) -> dict:
    """Remove your reaction from a message. Only call with the user's explicit approval."""
    message_id = _require_id(message_id)
    C.get_api().cancel_reaction(message_id)
    return {"unreacted": True, "message_id": message_id}


@tool(SEND, guard=True)
def line_unsend(message_id: str) -> dict:
    """Unsend (recall) a message you sent, for everyone in the chat. Only works on your own recent messages. Only call with the user's explicit approval."""
    message_id = _require_id(message_id)
    api = C.get_api()
    api.unsend_message(message_id)
    st = S.get_store()
    if st:
        st.mark_unsent(message_id)
    return {"unsent": True, "message_id": message_id}


@tool(MARK, guard=True)
def line_mark_read(chat_id: str) -> dict:
    """Mark a chat as read up to its latest message. This sends read receipts ("Read") to the other people in the chat — only call when the user asked for it."""
    chat_id = _require_chat(chat_id)
    api = C.get_api()
    msgs = [m for m in C.read_messages(api, chat_id, 1) if isinstance(m, dict)]
    if not msgs:
        return {"error": "no messages in chat"}
    last_id = str(msgs[0].get("id"))
    api.mark_as_read(chat_id, last_id)
    return {"marked_read": True, "up_to_message_id": last_id}
