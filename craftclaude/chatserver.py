"""Local web server behind the Claude panel.

Bound to 127.0.0.1 on a random port. Every API call must carry a random
per-run token and the Host header must be the loopback address, so web pages in
a browser can't drive it. Adapted from the Claude LibreOffice extension
(claudelo/chatserver.py): same page protocol, edit modes, permission cards and
SSE streaming, with the craft apps in place of LibreOffice."""

from __future__ import annotations

import json
import mimetypes
import os
import secrets
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from . import apps, core, history, settings
from .describe import always_label, describe_tool, describe_visual, status_label

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")
DEFAULT_LOGO = os.path.join(ROOT, "icons", "claude-64.png")
DEFAULT_THINKING = os.path.join(ROOT, "icons", "thinking.svg")

SYSTEM = """You are Claude, chatting with the user in a panel docked next to {name}, one of
the ArtCraft desktop apps. A message may start with a [{name} ...] block describing the app,
the open {noun} and where the user is; use it as context. You can use Markdown (it is rendered)."""

CHAT_ONLY_SYSTEM = """

In this mode you cannot change anything. If the user wants changes, tell them what to do or
give them the text to use, and mention once that they can let you edit by switching the mode
menu (below the message box) to "Ask before edits" or "Edit automatically"."""

LIVE_SYSTEM = """

You have `{key}` tools that drive the {name} window the user has open: changes appear there
immediately. When the user asks you to write, change, fix or add something, make the change
with the tools instead of only replying with the text. Inspect before you edit, and look at
the result (render/screenshot tools) when the change is visual. Don't save unless asked.
After making changes, say briefly what you changed."""

HEADLESS_SYSTEM = """

You have `{key}` tools, but they run headless: they work on their own copy of files and do
NOT change the window the user has open. Open the file the user means by its path (ask for
the path if you don't know it), make the changes, and save only when the user agrees to
writing the file. Tell the user to reopen the file in {name} to see the result. Files must be
under their home folder."""

ASK_SYSTEM = """ Reading is always allowed; the user is asked to approve each change. If they
decline, don't try again or work around it: ask what they would like instead."""

MODES = ("ask", "auto", "chat")


def _user_file(w: dict, key: str) -> str | None:
    p = os.path.expanduser(w.get(key) or "")
    return p if p and os.path.isfile(p) else None


def logo_path(w: dict, thinking: bool = False) -> tuple[str, bool]:
    if thinking:
        own = _user_file(w, "logo_thinking") or _user_file(w, "logo")
        return (own, False) if own else (DEFAULT_THINKING, True)
    return _user_file(w, "logo") or DEFAULT_LOGO, False


def look(cfg: dict | None = None) -> dict:
    """Personal look from ~/.config/craft-claude/config.json -> "window"."""
    w = (cfg or core.config()).get("window") or {}
    return {
        "name": w.get("name", "Claude"),
        "theme": w.get("theme", "auto"),
        "colors": w.get("colors", {}),
        "colors_dark": w.get("colors_dark", {}),
        "font": w.get("font"),
        "response_font": w.get("response_font"),
        "greeting": w.get("greeting"),
        "edit_mode_default": w.get("edit_mode", "ask"),
        "thinking_animation": w.get("thinking_animation",
                                    "none" if logo_path(w, thinking=True)[1] else "pulse"),
    }


def system_prompt(app: apps.App, mode: str, live: bool) -> str:
    s = SYSTEM.format(name=app.name, noun=app.noun)
    if mode == "chat":
        return s + CHAT_ONLY_SYSTEM
    s += (LIVE_SYSTEM if live else HEADLESS_SYSTEM).format(key=app.key, name=app.name)
    return s + (ASK_SYSTEM if mode == "ask" else "")


def context_block(app: apps.App, info: dict, window_title: str, include_selection: bool,
                  include_doc: bool, limit: int) -> str:
    """The [App ...] block sent before the user's message."""
    title = info.get("title") or apps.title_doc(window_title, app)
    where = "live (your tools act on the open window)" if info.get("live") else \
        "headless (your tools don't touch the open window)"
    head = f"[{app.name}, {where}"
    if title:
        head += f": {title}"
        if info.get("path"):
            head += f" ({info['path']})"
        elif info.get("live"):
            head += " (not saved yet)"
    head += "]"
    lines = [head]
    if include_selection and info.get("detail"):
        lines.append(f"Where the user is: {info['detail']}")
    if include_doc and info.get("raw") is not None:
        raw = json.dumps(info["raw"], ensure_ascii=False)
        if len(raw) > limit:
            raw = raw[:limit] + f"… [truncated, {len(raw) - limit} more characters]"
        lines.append(f"{app.name} state (from its inspect tool):\n<<<\n{raw}\n>>>")
    if info.get("error"):
        lines.append(f"(Couldn't read the app's state: {info['error']})")
    return "\n".join(lines)


class ChatState:
    def __init__(self, target_fn: Callable[[], tuple[apps.App | None, dict | None]] | None = None,
                 inspector: apps.Inspector | None = None, run=core.run_claude):
        self.target_fn = target_fn or self.default_target
        self.inspector = inspector or apps.Inspector()
        self.run = run
        self.sessions: dict[str, str] = {}
        self.chats: dict[str, str] = {}      # app -> history chat id of the conversation shown
        self.on_settings: Callable[[dict], None] | None = None   # the window applies button changes
        self.procs: list = []
        self.busy = False
        self.lock = threading.Lock()
        mode = (core.config().get("window") or {}).get("edit_mode", "ask")
        self.mode = mode if mode in MODES else "ask"
        self.emit: Callable[[dict], None] | None = None
        self.answering_app: str | None = None
        self.pending: dict[str, dict] = {}
        self.always: dict[str, set[str]] = {}
        self._anchor: dict | None = None  # set by the dock: the craft window the panel sits beside
        self.anchor_version = 0            # bumped when that window (or its title) changes
        self.anchor_cond = threading.Condition()

    @property
    def anchor(self) -> dict | None:
        return self._anchor

    @anchor.setter
    def anchor(self, c: dict | None) -> None:
        def key(x):
            return ((x or {}).get("address"), (x or {}).get("title"))
        with self.anchor_cond:
            changed = key(c) != key(self._anchor)
            self._anchor = c
            if changed:
                self.anchor_version += 1
                self.anchor_cond.notify_all()

    def wait_anchor(self, version: int, timeout: float = 25) -> int:
        """Block until the docked window differs from `version` (or timeout): the
        page long-polls this so it switches apps as soon as you do."""
        with self.anchor_cond:
            self.anchor_cond.wait_for(lambda: self.anchor_version != version, timeout)
            return self.anchor_version

    def default_target(self):
        c = self.anchor or apps.focused_craft()
        if not c:
            return None, None
        return apps.app_for_class(c.get("class", "")), c

    def answer_all(self, decision: str):
        for p in list(self.pending.values()):
            p["decision"] = decision
            p["event"].set()

    def summary(self, fast: bool = False) -> dict:
        """The header. fast: don't wait for the app's MCP server (use what's cached,
        else just the window title), so an app switch shows at once."""
        app, client = self.target_fn()
        if app is None:
            return {"app": None, "kind": None, "title": "", "line": "Open a craft app (DeckCraft, WordCraft, …)"}
        info = (self.inspector.peek(app) or {"live": apps.is_live(app)}) if fast else self.inspector.inspect(app)
        title = info.get("title") or apps.title_doc((client or {}).get("title", ""), app)
        mode_note = "Live" if info.get("live") else "Headless"
        if info.get("error"):
            line = f"{mode_note} · can't read the app: {info['error']}"[:160]
        else:
            line = " · ".join(x for x in (mode_note, info.get("line")) if x)
        return {"app": app.key, "app_name": app.name, "kind": app.kind, "noun": app.noun,
                "title": title, "line": line, "live": bool(info.get("live")),
                "dirty": bool(info.get("dirty"))}


def make_handler(state: ChatState, token: str, port_box: dict):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _host_ok(self) -> bool:
            return self.headers.get("Host") in (f"127.0.0.1:{port_box['port']}", f"localhost:{port_box['port']}")

        def _token_ok(self) -> bool:
            return secrets.compare_digest(self.headers.get("X-Token", ""), token)

        def _send(self, code: int, body: bytes, ctype: str = "application/json", extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj).encode())

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}") if n else {}

        # ---- GET

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, b"forbidden", "text/plain")
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path in ("/", "/index.html"):
                if not secrets.compare_digest(q.get("t", [""])[0], token):
                    return self._send(403, b"forbidden", "text/plain")
                return self._file(os.path.join(WEB_DIR, "index.html"), csp=True)
            if url.path.startswith("/assets/"):
                return self._file(os.path.join(WEB_DIR, os.path.basename(url.path)))
            if url.path == "/logo":
                w = core.config().get("window") or {}
                return self._file(logo_path(w, q.get("state", [""])[0] == "thinking")[0])
            if url.path.startswith("/api/settings") or url.path.startswith("/api/history"):
                if not self._token_ok():
                    return self._send(403, b"forbidden", "text/plain")
                if url.path == "/api/settings":
                    return self._json({"values": settings.current(), "models": settings.MODELS,
                                       "config_path": core.CONFIG_PATH})
                if url.path == "/api/history":
                    items = history.listing()
                    for c in items:
                        a = apps.APPS.get(c["app"])
                        c["app_name"] = a.name if a else c["app"]
                    return self._json({"chats": items, "enabled": bool(core.config().get("history", True)),
                                       "current": state.chats})
                if url.path == "/api/history/get":
                    try:
                        chat = history.get(q.get("id", [""])[0])
                    except ValueError:
                        chat = None
                    return self._json(chat) if chat else self._json({"error": "not found"}, 404)
            if url.path == "/api/wait":
                if not self._token_ok():
                    return self._send(403, b"forbidden", "text/plain")
                try:
                    v = int(q.get("v", ["-1"])[0])
                except ValueError:
                    v = -1
                return self._json({"v": state.wait_anchor(v)})
            if url.path == "/api/state":
                if not self._token_ok():
                    return self._send(403, b"forbidden", "text/plain")
                try:
                    doc = state.summary(fast=q.get("fast", [""])[0] == "1")
                except Exception as e:
                    core.log("summary: " + traceback.format_exc())
                    doc = {"app": None, "kind": None, "title": "", "line": str(e)}
                return self._json({"doc": doc, "look": look(), "busy": state.busy, "mode": state.mode,
                                   "answering": state.answering_app,
                                   "has_session": bool(doc.get("app") and doc["app"] in state.sessions)})
            self._send(404, b"not found", "text/plain")

        def _file(self, path: str, csp: bool = False):
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            extra = {"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                     "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'"} if csp else None
            self._send(200, data, ctype, extra)

        # ---- POST

        def do_POST(self):
            if not (self._host_ok() and self._token_ok()):
                return self._send(403, b"forbidden", "text/plain")
            path = urlparse(self.path).path
            try:
                body = self._body()
            except Exception:
                return self._json({"error": "bad request"}, 400)
            try:
                if path == "/api/send":
                    return self._stream(body)
                if path == "/api/permission":
                    return self._permission(body)
                if path == "/api/permission/answer":
                    p = state.pending.get(str(body.get("id")))
                    if not p:
                        return self._json({"error": "That request has expired."}, 404)
                    decision = body.get("decision")
                    if decision == "always":
                        state.always.setdefault(p["app"], set()).add(p["tool"])
                    p["decision"] = "allow" if decision in ("allow", "always") else "deny"
                    p["event"].set()
                    return self._json({"ok": True})
                if path == "/api/mode":
                    if body.get("mode") not in MODES:
                        return self._json({"error": "unknown mode"}, 400)
                    state.mode = body["mode"]
                    return self._json({"ok": True, "mode": state.mode})
                if path == "/api/stop":
                    state.answer_all("deny")
                    for p in list(state.procs):
                        try:
                            p.kill()
                        except Exception:
                            pass
                    return self._json({"ok": True})
                if path == "/api/new":
                    app = body.get("app")
                    if app in apps.APPS:
                        state.sessions.pop(app, None)
                        state.always.pop(app, None)
                        state.chats.pop(app, None)
                    return self._json({"ok": True})
                if path == "/api/settings":
                    return self._settings(body)
                if path == "/api/history/open":
                    if state.busy:
                        return self._json({"error": "Wait until Claude has finished answering."}, 409)
                    try:
                        chat = history.get(str(body.get("id", "")))
                    except ValueError:
                        chat = None
                    if not chat or chat.get("app") not in apps.APPS:
                        return self._json({"error": "That chat is gone."}, 404)
                    app = chat["app"]
                    state.chats[app] = chat["id"]
                    state.always.pop(app, None)
                    if chat.get("session_id"):
                        state.sessions[app] = chat["session_id"]
                    else:
                        state.sessions.pop(app, None)
                    a = apps.APPS[app]
                    return self._json({**chat, "app_name": a.name, "kind": a.kind, "noun": a.noun})
                if path == "/api/history/delete":
                    cid = str(body.get("id", ""))
                    try:
                        history.delete(cid)
                    except ValueError:
                        return self._json({"error": "bad id"}, 400)
                    for app, c in list(state.chats.items()):
                        if c == cid:
                            state.chats.pop(app)
                    return self._json({"ok": True})
                if path == "/api/history/clear":
                    n = history.clear()
                    state.chats.clear()
                    return self._json({"ok": True, "deleted": n})
            except Exception as e:
                core.log("chat api: " + traceback.format_exc())
                return self._json({"error": str(e)}, 500)
            self._send(404, b"not found", "text/plain")

        def _settings(self, body: dict):
            try:
                values = settings.reset() if body.get("reset") else settings.save(body.get("changes") or {})
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            if body.get("reset") or "window.edit_mode" in (body.get("changes") or {}):
                state.mode = values["window.edit_mode"]
            if state.on_settings:
                try:
                    state.on_settings(core.config())
                except Exception:
                    core.log("on_settings: " + traceback.format_exc())
            return self._json({"values": values})

        def _stream(self, body: dict):
            msg = (body.get("message") or "").strip()
            if not msg:
                return self._json({"error": "empty message"}, 400)
            shown = str(body.get("shown") or msg)[:20000]   # what the page showed (suggestions differ)
            target, client = state.target_fn()
            want = body.get("app")
            if want in apps.APPS and (target is None or target.key != want):
                # the page shows the app it was looking at when the user hit Send
                target, client = apps.APPS[want], None
            if target is None:
                return self._json({"error": "No craft app is open. Open DeckCraft, WordCraft, … first."}, 409)
            if not state.lock.acquire(blocking=False):
                return self._json({"error": "Claude is still answering."}, 409)
            try:
                opts = body.get("options") or {}
                mode = opts.get("mode") if opts.get("mode") in MODES else state.mode
                edit = mode in ("ask", "auto")
                cfg = core.config()
                info = state.inspector.inspect(target, max_age=0)
                header = context_block(target, info, (client or {}).get("title", ""),
                                       bool(opts.get("selection", True)), bool(opts.get("document")),
                                       int(cfg["max_doc_chars"]))
                read_only = state.inspector.read_only_tools(target) if mode == "ask" else []

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                wlock = threading.Lock()

                rec = history.Recorder() if cfg.get("history", True) else None
                chat_id = None
                if rec is not None:
                    try:
                        chat_id = state.chats.get(target.key)
                        if not chat_id or history.get(chat_id) is None:
                            chat_id = state.chats[target.key] = history.create(target.key, shown)["id"]
                        history.add(chat_id, {"role": "user", "text": shown})
                    except Exception:
                        core.log("history: " + traceback.format_exc())
                        rec = None

                def emit(ev: dict):
                    if rec is not None:
                        rec.event(ev)
                    if ev.get("type") == "tool":
                        ev = {**ev, "label": status_label(ev.get("name", ""), target.noun)}
                    with wlock:
                        try:
                            self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
                            self.wfile.flush()
                        except Exception:
                            pass

                state.busy = True
                state.emit = emit
                state.answering_app = target.key
                emit({"type": "start", "app": target.key, "live": bool(info.get("live"))})
                approval = (f"http://127.0.0.1:{port_box['port']}/api/permission", token) if mode == "ask" else None
                ans = state.run(header + "\n\n" + msg, system_prompt(target, mode, bool(info.get("live"))),
                                target.key, state.sessions.get(target.key), allow_edit=edit,
                                read_only=read_only, cfg=cfg, procs=state.procs, on_event=emit,
                                approval=approval)
                if ans.session_id:
                    state.sessions[target.key] = ans.session_id
                if rec is not None and chat_id:
                    try:
                        history.add(chat_id, rec.message(ans.text, ans.error), ans.session_id)
                    except Exception:
                        core.log("history: " + traceback.format_exc())
                state.inspector.cache.pop(target.key, None)
                emit({"type": "error", "message": ans.error} if ans.error
                     else {"type": "done", "text": ans.text})
            finally:
                state.emit = None
                state.answering_app = None
                state.answer_all("deny")
                state.busy = False
                state.lock.release()

        def _permission(self, body: dict):
            """From approver.py: may Claude run this tool? Asks the user in the panel."""
            name = str(body.get("tool_name") or "")
            parts = name.split("__")
            app = parts[1] if len(parts) >= 3 else (state.answering_app or "")
            short = parts[-1]
            args = body.get("input") if isinstance(body.get("input"), dict) else {}
            deny = {"behavior": "deny", "message": "The user did not allow this change."}
            if app != state.answering_app:  # only the app being answered about, never another server
                return self._json(deny)
            if state.mode == "auto" or short in state.always.get(app, set()):
                return self._json({"behavior": "allow"})
            emit = state.emit
            if emit is None or state.mode != "ask":
                return self._json(deny)
            pid = secrets.token_hex(6)
            p = state.pending[pid] = {"event": threading.Event(), "decision": "deny", "tool": short, "app": app}
            title, detail = describe_tool(app, short, args)
            emit({"type": "permission", "id": pid, "tool": short, "title": title, "detail": detail,
                  "always_label": always_label(short), **describe_visual(short, args)})
            try:
                p["event"].wait(float(core.config().get("timeout", 600)))
            finally:
                state.pending.pop(pid, None)
            emit({"type": "permission_done", "id": pid, "decision": p["decision"]})
            return self._json({"behavior": "allow"} if p["decision"] == "allow" else deny)

    return Handler


class ChatServer:
    def __init__(self, state: ChatState | None = None):
        self.state = state or ChatState()
        self.token = secrets.token_urlsafe(24)
        port_box: dict = {}
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state, self.token, port_box))
        self.httpd.daemon_threads = True
        self.port = port_box["port"] = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.state.inspector.close()


if __name__ == "__main__":  # run the server alone and open the page in any browser (for development)
    import time
    srv = ChatServer()
    print(srv.url, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.close()
