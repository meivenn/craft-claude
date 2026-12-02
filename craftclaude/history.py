"""Chat history: each conversation is a JSON file in
~/.local/share/craft-claude/history, readable only by you.

A chat keeps the app it was with, the Claude session id (so reopening it lets
Claude carry on where it left off) and the messages as the panel showed them:
your messages, and Claude's answers as text parts and permission cards."""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time

from . import core

HISTORY_DIR = os.path.join(core.HOME, ".local", "share", "craft-claude", "history")
MAX_CHATS = 500
ID = re.compile(r"^[0-9]{10}-[0-9a-f]{8}$")
_lock = threading.Lock()


def _path(chat_id: str) -> str:
    if not ID.match(chat_id or ""):
        raise ValueError("bad chat id")
    return os.path.join(HISTORY_DIR, chat_id + ".json")


def _write(chat: dict) -> None:
    os.makedirs(HISTORY_DIR, mode=0o700, exist_ok=True)
    path = _path(chat["id"])
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(chat, f, ensure_ascii=False)
    os.replace(tmp, path)


def create(app: str, title: str) -> dict:
    now = time.time()
    chat = {"id": f"{int(now)}-{secrets.token_hex(4)}", "app": app, "title": _title(title),
            "created": now, "updated": now, "session_id": None, "messages": []}
    with _lock:
        _write(chat)
        _prune()
    return chat


def _title(text: str) -> str:
    text = " ".join((text or "").split())
    return text[:80] + ("…" if len(text) > 80 else "") or "Chat"


def get(chat_id: str) -> dict | None:
    try:
        with open(_path(chat_id)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def add(chat_id: str, message: dict, session_id: str | None = None) -> None:
    with _lock:
        chat = get(chat_id)
        if chat is None:
            return
        chat["messages"].append(message)
        chat["updated"] = time.time()
        if session_id:
            chat["session_id"] = session_id
        _write(chat)


def listing() -> list[dict]:
    """All chats, newest first, without their messages."""
    out = []
    try:
        names = os.listdir(HISTORY_DIR)
    except FileNotFoundError:
        return []
    for name in names:
        if not name.endswith(".json"):
            continue
        chat = get(name[:-5])
        if not chat:
            continue
        out.append({"id": chat["id"], "app": chat.get("app"), "title": chat.get("title") or "Chat",
                    "updated": chat.get("updated", 0),
                    "count": sum(1 for m in chat.get("messages", []) if m.get("role") == "user")})
    out.sort(key=lambda c: c["updated"], reverse=True)
    return out


def delete(chat_id: str) -> bool:
    with _lock:
        try:
            os.remove(_path(chat_id))
            return True
        except FileNotFoundError:
            return False


def clear() -> int:
    n = 0
    for c in listing():
        n += delete(c["id"])
    return n


def _prune() -> None:
    chats = listing()
    for c in chats[MAX_CHATS:]:
        try:
            os.remove(_path(c["id"]))
        except OSError:
            pass


class Recorder:
    """Builds one answer's parts from the events streamed to the page."""

    def __init__(self):
        self.parts: list[dict] = []
        self.cards: dict[str, dict] = {}

    def _md(self) -> dict:
        if not self.parts or "md" not in self.parts[-1]:
            self.parts.append({"md": ""})
        return self.parts[-1]

    def event(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "delta":
            self._md()["md"] += ev.get("text", "")
        elif t == "block":
            if self.parts and self.parts[-1].get("md"):
                self.parts[-1]["md"] += "\n\n"
        elif t == "permission":
            card = {"card": ev.get("title", ""), "decision": "deny"}
            self.cards[str(ev.get("id"))] = card
            self.parts.append(card)
        elif t == "permission_done":
            card = self.cards.get(str(ev.get("id")))
            if card:
                card["decision"] = ev.get("decision", "deny")

    def message(self, final_text: str = "", error: str | None = None) -> dict:
        parts = [p for p in self.parts if "card" in p or p.get("md", "").strip()]
        for p in parts:
            if "md" in p:
                p["md"] = p["md"].strip()
        if not any("md" in p for p in parts) and final_text:
            parts.append({"md": final_text})
        msg: dict = {"role": "assistant", "parts": parts}
        if error:
            msg["error"] = error
        return msg
