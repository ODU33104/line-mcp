"""Local contact notes ("who is this person / what matters with them").

Stored beside the session file (``~/.line-mcp/notes.json``, mode 600) like
the outbox/templates: notes are private context the user/AI wrote, never
sent to LINE. Keyed by contact mid (chat_id for DMs) or a free-form name.
"""

from __future__ import annotations

import os
import threading
import time

from . import client as C
from .outbox import _load, _save

_lock = threading.Lock()
MAX_NOTE_CHARS = 2000


def notes_path() -> str:
    return os.environ.get("LINE_MCP_NOTES") or os.path.join(
        os.path.dirname(C.session_path()), "notes.json")


def _key(key: str) -> str:
    key = str(key or "").strip()
    if not key:
        raise ValueError("contact key must not be empty (mid/chat_id or name)")
    return key


def save(key: str, note: str, name: str = "") -> dict:
    key = _key(key)
    note = str(note or "").strip()
    if not note:
        raise ValueError("note must not be empty")
    if len(note) > MAX_NOTE_CHARS:
        raise ValueError(f"note is too long ({len(note)} chars, max {MAX_NOTE_CHARS})")
    with _lock:
        data = _load(notes_path())
        notes = data.setdefault("notes", {})
        existed = key in notes
        notes[key] = {"note": note, "name": str(name or "").strip() or None,
                      "updated_ms": int(time.time() * 1000)}
        _save(notes_path(), data)
    return {"saved": True, "key": key, "updated_existing": existed}


def get(key: str) -> dict:
    key = _key(key)
    with _lock:
        notes = _load(notes_path()).get("notes") or {}
    entry = notes.get(key)
    if not isinstance(entry, dict):
        return {"found": False, "key": key}
    return {"found": True, "key": key, "name": entry.get("name"),
            "note": entry.get("note"), "updated_ms": entry.get("updated_ms")}


def list_all() -> list[dict]:
    with _lock:
        notes = _load(notes_path()).get("notes") or {}
    return [
        {"key": k, "name": v.get("name"), "note": v.get("note"),
         "updated_ms": v.get("updated_ms")}
        for k, v in sorted(notes.items()) if isinstance(v, dict)
    ]


def delete(key: str) -> dict:
    key = _key(key)
    with _lock:
        data = _load(notes_path())
        notes = data.get("notes") or {}
        if key not in notes:
            return {"deleted": False, "key": key, "error": "not found"}
        del notes[key]
        _save(notes_path(), data)
    return {"deleted": True, "key": key}
