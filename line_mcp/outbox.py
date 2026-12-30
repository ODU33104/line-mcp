"""Local scheduled-send queue + message templates.

Both live beside the session file (``~/.line-mcp/outbox.json`` /
``templates.json``, mode 600): they hold message text the user plans to
send, so treat them like the session. Nothing here talks to LINE — the
server (or ``line-mcp outbox run-due``) sends due items through the same
guarded path as an immediate send. While no server/CLI is running,
scheduled messages simply wait; they are never sent by a third party.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import threading
import time
from datetime import datetime, timezone

from . import client as C

MAX_DELAY_MS = 30 * 24 * 3600 * 1000  # schedule at most 30 days ahead
_lock = threading.Lock()


def _path(name: str, env: str) -> str:
    return os.environ.get(env) or os.path.join(os.path.dirname(C.session_path()), name)


def outbox_path() -> str:
    return _path("outbox.json", "LINE_MCP_OUTBOX")


def templates_path() -> str:
    return _path("templates.json", "LINE_MCP_TEMPLATES")


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"cannot read {path}: {exc}") from exc


def _save(path: str, data: dict) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    os.replace(tmp, path)


def _iso(ms: int) -> str | None:
    return C._iso(ms)


def parse_send_at(send_at: str = "", delay_minutes: int = 0, *, now_ms: int | None = None) -> int:
    """Resolve an ISO-8601 time or a delay into epoch ms; validate the range."""
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    if delay_minutes:
        if int(delay_minutes) < 0:
            raise ValueError("delay_minutes must not be negative")
        target = now + int(delay_minutes) * 60_000
    elif str(send_at or "").strip():
        raw = str(send_at).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(
                f"send_at must be ISO 8601 (e.g. 2026-12-31T09:00:00+09:00), got {send_at!r}"
            ) from exc
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
        target = int(dt.astimezone(timezone.utc).timestamp() * 1000)
    else:
        raise ValueError("give send_at (ISO 8601) or delay_minutes")
    if target <= now:
        raise ValueError("send time is in the past — pick a future time")
    if target - now > MAX_DELAY_MS:
        raise ValueError("send time is more than 30 days ahead")
    return target


# -- scheduled sends ----------------------------------------------------------


def schedule(chat_id: str, text: str, send_at_ms: int, chat_name: str | None = None) -> dict:
    item = {
        "id": secrets.token_hex(4),
        "chat_id": chat_id,
        "chat_name": chat_name,
        "text": text,
        "send_at_ms": int(send_at_ms),
        "send_at": _iso(int(send_at_ms)),
        "created_ms": int(time.time() * 1000),
        "status": "pending",
    }
    with _lock:
        data = _load(outbox_path())
        items = data.setdefault("items", [])
        items.append(item)
        _save(outbox_path(), data)
    return dict(item)


def list_items(status: str = "") -> list[dict]:
    with _lock:
        items = _load(outbox_path()).get("items") or []
    items = [dict(i) for i in items if isinstance(i, dict)]
    if status:
        items = [i for i in items if i.get("status") == status]
    return sorted(items, key=lambda i: i.get("send_at_ms") or 0)


def cancel(item_id: str) -> dict:
    with _lock:
        data = _load(outbox_path())
        for i in data.get("items") or []:
            if i.get("id") == item_id:
                if i.get("status") != "pending":
                    return {"cancelled": False, "id": item_id,
                            "status": i.get("status"),
                            "error": "only pending items can be cancelled"}
                i["status"] = "cancelled"
                _save(outbox_path(), data)
                return {"cancelled": True, "id": item_id}
    return {"cancelled": False, "id": item_id, "error": "not found"}


def due_items(now_ms: int | None = None) -> list[dict]:
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    return [i for i in list_items("pending") if (i.get("send_at_ms") or 0) <= now]


def _update(item_id: str, **fields) -> None:
    with _lock:
        data = _load(outbox_path())
        for i in data.get("items") or []:
            if i.get("id") == item_id:
                i.update(fields)
        _save(outbox_path(), data)


def run_due(send_fn, *, now_ms: int | None = None) -> dict:
    """Send every due pending item via ``send_fn(chat_id, text) -> result``.

    The caller supplies the guarded send (rate limit + abuse cooldown).
    Stops at the first failure so a restriction signal is never retried in
    a loop; the failed item is marked failed with the error, the rest stay
    pending.
    """
    sent, failed = [], None
    for item in due_items(now_ms):
        try:
            result = send_fn(item["chat_id"], item["text"])
        except Exception as exc:
            _update(item["id"], status="failed", error=str(exc)[:300])
            failed = {"id": item["id"], "error": str(exc)[:300]}
            break
        _update(item["id"], status="sent", sent_ms=int(time.time() * 1000),
                message_id=(result or {}).get("message_id") if isinstance(result, dict) else None)
        sent.append(item["id"])
    return {"sent": sent, "failed": failed,
            "still_pending": len(list_items("pending"))}


# -- templates ----------------------------------------------------------------

_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+)\}")


def template_save(name: str, text: str) -> dict:
    name = str(name or "").strip()
    if not name:
        raise ValueError("template name must not be empty")
    if not str(text or "").strip():
        raise ValueError("template text must not be empty")
    with _lock:
        data = _load(templates_path())
        templates = data.setdefault("templates", {})
        existed = name in templates
        templates[name] = {"text": text, "updated_ms": int(time.time() * 1000)}
        _save(templates_path(), data)
    return {"saved": True, "name": name, "updated_existing": existed,
            "placeholders": sorted(set(_PLACEHOLDER.findall(text)))}


def template_list() -> list[dict]:
    with _lock:
        templates = _load(templates_path()).get("templates") or {}
    return [
        {"name": n, "text": t.get("text"),
         "placeholders": sorted(set(_PLACEHOLDER.findall(t.get("text") or "")))}
        for n, t in sorted(templates.items()) if isinstance(t, dict)
    ]


def template_delete(name: str) -> dict:
    with _lock:
        data = _load(templates_path())
        templates = data.get("templates") or {}
        if name not in templates:
            return {"deleted": False, "name": name, "error": "not found"}
        del templates[name]
        _save(templates_path(), data)
    return {"deleted": True, "name": name}


def template_render(name: str, variables: dict | None = None) -> str:
    with _lock:
        templates = _load(templates_path()).get("templates") or {}
    entry = templates.get(name)
    if not isinstance(entry, dict):
        raise ValueError(f"template {name!r} not found — see line_template_list")
    text = entry.get("text") or ""
    variables = variables or {}
    missing = [p for p in set(_PLACEHOLDER.findall(text)) if p not in variables]
    if missing:
        raise ValueError(f"missing template variables: {', '.join(sorted(missing))}")
    return _PLACEHOLDER.sub(lambda m: str(variables[m.group(1)]), text)


# -- preview ------------------------------------------------------------------


def preview(chat_id: str, chat_name: str | None, text: str) -> dict:
    """What an immediate send would do, without sending anything."""
    text = str(text or "")
    warnings = []
    if not text.strip():
        warnings.append("text is empty / 本文が空です")
    if len(text) > 1000:
        warnings.append(f"long message ({len(text)} chars) / 長文です")
    if re.search(r"https?://", text):
        warnings.append("contains a URL / URLを含みます")
    return {
        "would_send": bool(text.strip()),
        "chat_id": chat_id,
        "chat_name": chat_name or chat_id,
        "text": text,
        "chars": len(text),
        "lines": text.count("\n") + 1 if text else 0,
        "warnings": warnings,
        "sent": False,
        "note": "Preview only — nothing was sent. Use line_send with the "
                "user's explicit approval of this exact text.",
    }
