"""The craft apps: which one is focused (Hyprland), whether it runs live (its
control port is open) or headless, what the header shows, and which of its
MCP tools only read."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field

from . import core
from .mcpclient import McpClient

CLASS_PREFIX = "ai.storyteller."


@dataclass(frozen=True)
class App:
    key: str                 # deckcraft
    name: str                # DeckCraft
    kind: str                # presentation / text / spreadsheet / image / photos / pdf
    port: int | None         # control port craft-mcp connects to (None: headless only)
    inspect: str | None      # read-only tool the header calls when live
    noun: str = "document"


APPS: dict[str, App] = {a.key: a for a in (
    App("deckcraft", "DeckCraft", "presentation", 7990, "inspect_document", "presentation"),
    App("wordcraft", "WordCraft", "text", 7991, "list_documents", "document"),
    App("gridcraft", "GridCraft", "spreadsheet", 7992, "inspect_workbook", "workbook"),
    App("photocraft", "PhotoCraft", "image", 7993, "session_list", "image"),
    App("lightcraft", "LightCraft", "photos", 7980, "doc_inspect", "library"),
    App("pdfcraft", "PdfCraft", "pdf", None, None, "PDF"),
)}

# Tools that don't change anything but aren't annotated readOnlyHint (they move
# the view or the selection). Pre-allowed in "Ask before edits" like the readers.
NAVIGATION_TOOLS: dict[str, tuple[str, ...]] = {
    "deckcraft": ("go_to_slide", "select"),
    "wordcraft": ("select_text",),
    "gridcraft": ("select",),
    "photocraft": ("doc_select",),
    "lightcraft": ("select_photos",),
    "pdfcraft": (),
}

# Used when the server can't be asked (annotations are the main source).
FALLBACK_READ_ONLY: dict[str, tuple[str, ...]] = {
    "deckcraft": ("list_commands", "inspect_document", "inspect_slide", "render_slide", "screenshot"),
    "wordcraft": ("list_commands", "get_text", "inspect_document", "render_page", "list_documents",
                  "parity", "screenshot", "ui_inspect"),
    "gridcraft": ("list_windows", "list_commands", "inspect_workbook", "read_range", "get_cell",
                  "evaluate_formula", "screenshot", "list_functions"),
    "photocraft": ("command_list", "doc_inspect", "doc_render_preview", "jobs_list", "render_preview",
                   "session_list", "ui_inspect", "ui_screenshot"),
    "lightcraft": ("list_commands", "command_list", "doc_inspect", "get_develop", "list_controls",
                   "query_photos", "render_photo", "render_preview"),
    "pdfcraft": ("doc_list", "doc_info", "doc_inspect", "page_render", "render_preview", "text_extract",
                 "text_find", "text_word_count", "text_styles", "bookmark_list", "form_fields",
                 "comment_list", "object_list", "command_list", "link_list", "text_lines",
                 "text_paragraphs", "text_fonts", "accessibility_check"),
}


def app_for_class(cls: str) -> App | None:
    if cls and cls.startswith(CLASS_PREFIX):
        return APPS.get(cls[len(CLASS_PREFIX):])
    return None


# --------------------------------------------------------------------------
# Hyprland
# --------------------------------------------------------------------------


def hypr_socket_path() -> str | None:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    run = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(run, "hypr", sig, ".socket.sock") if sig and run else None


def hypr_request(cmd: str, timeout: float = 3) -> str | None:
    """One request on Hyprland's control socket (what hyprctl does, without
    starting a process). None when the socket can't be reached."""
    path = hypr_socket_path()
    if not path:
        return None
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall(cmd.encode())
            out = b""
            while chunk := s.recv(65536):
                out += chunk
        return out.decode(errors="replace")
    except OSError:
        return None


def hyprctl_json(what: str):
    out = hypr_request(f"j/{what}")
    if out is None:
        try:
            out = subprocess.run(["hyprctl", what, "-j"], capture_output=True, text=True, timeout=3).stdout
        except Exception:
            return None
    try:
        return json.loads(out) if out.strip() else None
    except ValueError:
        return None


def craft_clients(clients: list | None = None) -> list[dict]:
    """Craft windows, most recently focused first."""
    clients = hyprctl_json("clients") if clients is None else clients
    out = [c for c in clients or [] if app_for_class(c.get("class", ""))]
    return sorted(out, key=lambda c: c.get("focusHistoryID", 1 << 30))


def focused_craft(clients: list | None = None, hint: str | None = None) -> dict | None:
    """The craft window the user is working in: the focused one, or (when the
    panel itself has focus) the most recently focused one. `hint` is the address
    from the last activewindow event: right after a switch, Hyprland's focus
    order in `clients` can still be the old one."""
    cs = craft_clients(clients)
    if hint:
        for c in cs:
            if c.get("address") == hint:
                return c
    return cs[0] if cs else None


APP_SUFFIX = re.compile(r"\s*[—–-]\s*(DeckCraft|WordCraft|GridCraft|PhotoCraft|LightCraft|PdfCraft)\s*$")


def title_doc(title: str, app: App) -> str:
    """'Report.docx - WordCraft' -> 'Report.docx'; a bare app name -> ''."""
    t = APP_SUFFIX.sub("", title or "").strip()
    if t.lower() == app.name.lower():
        return ""
    return t.replace(f"{app.name} — ", "")


# --------------------------------------------------------------------------
# Live or headless
# --------------------------------------------------------------------------


def port_open(port: int | None) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def photocraft_token(port: int = 7993) -> str:
    """Where photocraft-control keeps PhotoCraft's control token (never read here)."""
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run, "photocraft", f"control-{port}.token")


def is_live(app: App) -> bool:
    """The same test craft-mcp makes: is the app's control port open (and, for
    PhotoCraft, is there a token file for its bridge)?"""
    if not port_open(app.port):
        return False
    if app.key == "photocraft":
        return os.path.isfile(photocraft_token(app.port))
    return True


# --------------------------------------------------------------------------
# Header summaries (pure: take the inspect tool's JSON)
# --------------------------------------------------------------------------


def _base(path) -> str:
    return os.path.basename(str(path)) if path else ""


def summarize(app_key: str, data) -> dict:
    """{'title', 'line', 'detail'} for the header from the app's inspect result.
    detail is a short description of where the user is, for Claude's context."""
    if not isinstance(data, dict):
        return {"title": "", "line": "", "detail": ""}
    if app_key == "deckcraft":
        slides = data.get("slides") or []
        sel = data.get("selection") or {}
        cur = sel.get("slide")
        title = data.get("title") or _base(data.get("path"))
        n = len(slides)
        # selection.slide is the 0-based index of the current slide
        line = f"Slide {cur + 1} of {n}" if isinstance(cur, int) and n else f"{n} slide{'s' if n != 1 else ''}"
        detail = line
        shapes = sel.get("shapes") or []
        if shapes:
            line += f" · {len(shapes)} selected"
            detail += f", shapes {shapes} selected"
        return {"title": title, "line": line, "detail": detail, "dirty": data.get("dirty"),
                "path": data.get("path")}
    if app_key == "wordcraft":
        docs = data.get("documents") or []
        act = next((d for d in docs if d.get("active")), docs[0] if docs else {})
        line = f"{len(docs)} documents open" if len(docs) > 1 else ""
        return {"title": act.get("title") or _base(act.get("path")), "line": line,
                "detail": f"document id {act.get('id')}" if act else "", "dirty": act.get("dirty"),
                "path": act.get("path")}
    if app_key == "gridcraft":
        sheets = data.get("sheets") or []
        i = data.get("activeSheet") or 0
        sheet = sheets[i].get("name") if 0 <= i < len(sheets) else ""
        sel = data.get("selection") or data.get("activeCell") or ""
        line = " · ".join(x for x in (sheet, sel) if x)
        return {"title": data.get("title") or _base(data.get("path")), "line": line,
                "detail": f"sheet {sheet}, selection {sel}" if sheet else "", "dirty": data.get("dirty"),
                "path": data.get("path")}
    if app_key == "photocraft":
        raw = None
        if isinstance(data.get("session"), dict):   # bridge mode: the whole UI state
            raw = {"session": data["session"], "document": data.get("document")}
            data = data["session"]
        docs = data.get("documents") or []
        act = data.get("active")
        d = next((x for x in docs if x.get("index") == act), None)
        if not d:
            return {"title": "", "line": "No image open", "detail": "", **({"raw": raw} if raw else {})}
        size = f"{d.get('width')} × {d.get('height')} px" if d.get("width") else ""
        out = {"title": d.get("name") or _base(d.get("path")), "line": size,
               "detail": f"document index {act}, {size}", "dirty": d.get("dirty"), "path": d.get("path")}
        return {**out, "raw": raw} if raw else out
    if app_key == "lightcraft":
        lib = data.get("library") or {}
        stats = data.get("stats") or {}
        sel = (lib.get("selection") or {})
        n = len(sel.get("ids") or [])
        parts = [lib.get("sourceLabel") or "", f"{stats.get('photos', 0)} photos" if stats else ""]
        if n:
            parts.append(f"{n} selected")
        detail = f"source {lib.get('sourceLabel')}, active photo {sel.get('active')}, selected {sel.get('ids')}"
        return {"title": "", "line": " · ".join(p for p in parts if p), "detail": detail}
    if app_key == "pdfcraft":
        docs = data.get("documents") or []
        return {"title": "", "line": f"{len(docs)} open in Claude's session" if docs else "", "detail": ""}
    return {"title": "", "line": "", "detail": ""}


# --------------------------------------------------------------------------
# One MCP connection per app, for the header and the read-only tool list
# --------------------------------------------------------------------------


@dataclass
class _Conn:
    client: McpClient
    live: bool
    tools: list = field(default_factory=list)


NOT_NOW = re.compile(r"not available right now:\s*(.+)$", re.S)


class Inspector:
    """Keeps an MCP client per app (restarted when the app goes live/headless)."""

    def __init__(self, cfg_fn=core.config):
        self.cfg_fn = cfg_fn
        self.conns: dict[str, _Conn] = {}
        self.lock = threading.Lock()
        self.cache: dict[str, tuple[float, dict]] = {}

    def _conn(self, app: App) -> _Conn:
        live = is_live(app)
        c = self.conns.get(app.key)
        if c and c.client.alive and c.live == live:
            return c
        if c:
            c.client.close()
        client = McpClient(core.mcp_command(self.cfg_fn(), app.key))
        c = self.conns[app.key] = _Conn(client, live)
        try:
            c.tools = client.tools()
        except Exception as e:
            core.log(f"{app.key} tools/list: {e}")
        return c

    def read_only_tools(self, app: App) -> list[str]:
        """Tools annotated readOnlyHint, plus the navigation tools; falls back to
        a fixed list if the server can't be asked."""
        try:
            with self.lock:
                tools = self._conn(app).tools
        except Exception as e:
            core.log(f"{app.key} read-only tools: {e}")
            tools = []
        names = [t["name"] for t in tools if (t.get("annotations") or {}).get("readOnlyHint") is True]
        if not tools:
            names = list(FALLBACK_READ_ONLY.get(app.key, ()))
        present = {t["name"] for t in tools}
        names += [n for n in NAVIGATION_TOOLS.get(app.key, ()) if not present or n in present]
        return sorted(set(names))

    def peek(self, app: App, max_age: float = 30) -> dict | None:
        """The last summary for `app` if it's recent, without asking the app."""
        hit = self.cache.get(app.key)
        return hit[1] if hit and time.monotonic() - hit[0] < max_age else None

    def inspect(self, app: App, max_age: float = 1.5) -> dict:
        """The header summary for `app` (cached briefly). Only live apps are
        asked: a headless server knows nothing about the open window."""
        now = time.monotonic()
        hit = self.cache.get(app.key)
        if hit and now - hit[0] < max_age:
            return hit[1]
        live = is_live(app)
        out = {"live": live}
        if live and app.inspect:
            try:
                with self.lock:
                    data = self._conn(app).client.call(app.inspect, timeout=4)
                out["raw"] = data
                out.update(summarize(app.key, data))   # may narrow "raw" to the useful part
            except Exception as e:
                m = NOT_NOW.search(str(e))
                if m:      # e.g. DeckCraft's start screen: "no presentation open"
                    out["line"] = m.group(1).strip().rstrip(".").capitalize()
                else:
                    out["error"] = str(e)
        # after an error, wait a while before starting the MCP server again
        self.cache[app.key] = (now + (8 if "error" in out else 0), out)
        return out

    def close(self) -> None:
        for c in self.conns.values():
            c.client.close()
        self.conns.clear()
