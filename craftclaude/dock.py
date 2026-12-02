"""Docking the panel beside the focused craft window on Hyprland (Lua config,
0.57+: dispatchers are Lua expressions such as hl.dsp.window.move{...}).

The panel is a floating, fixed-width window:
- beside a floating craft window: on its right; if there is no room the app is
  narrowed to make room (and given its width back when the panel leaves);
- over a tiled craft window: along its right edge (tiled layouts can't be
  narrowed reliably, and we never change the user's layout).

plan() is pure so it can be tested; Docker applies plans and follows focus."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import apps, core

PANEL_CLASS = "craft-claude"


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h


@dataclass(frozen=True)
class Plan:
    panel: Rect
    app: Rect | None = None      # new geometry for the app, when it is narrowed


def usable_area(monitor: dict) -> Rect:
    """The monitor in layout coordinates (logical pixels) minus reserved bars."""
    scale = float(monitor.get("scale") or 1)
    w = round(monitor["width"] / scale)
    h = round(monitor["height"] / scale)
    if monitor.get("transform", 0) in (1, 3, 5, 7):
        w, h = h, w
    res = monitor.get("reserved") or [0, 0, 0, 0]   # left, top, right, bottom
    return Rect(monitor["x"] + res[0], monitor["y"] + res[1], w - res[0] - res[2], h - res[1] - res[3])


def plan(app: Rect, floating: bool, area: Rect, width: int, gap: int = 6, min_app: int = 640) -> Plan:
    width = min(width, max(280, area.w // 2))
    if not floating:
        return Plan(Rect(app.right - width, app.y, width, app.h))
    if app.right + gap + width <= area.right:
        return Plan(Rect(app.right + gap, app.y, width, app.h))
    new_w = area.right - width - gap - app.x
    if min_app <= new_w < app.w:
        narrowed = Rect(app.x, app.y, new_w, app.h)
        return Plan(Rect(narrowed.right + gap, app.y, width, app.h), narrowed)
    # can't narrow it further: sit over its right edge
    return Plan(Rect(app.right - width, app.y, width, app.h))


def rect_of(client: dict) -> Rect:
    return Rect(int(client["at"][0]), int(client["at"][1]), int(client["size"][0]), int(client["size"][1]))


# --------------------------------------------------------------------------
# Talking to Hyprland
# --------------------------------------------------------------------------


def dispatch(expr: str) -> str:
    """Run one Lua dispatcher, e.g. 'hl.dsp.window.float({action="enable"})'."""
    try:
        r = subprocess.run(["hyprctl", "dispatch", expr], capture_output=True, text=True, timeout=3)
        out = (r.stdout + r.stderr).strip()
        if out != "ok":
            core.log(f"dispatch {expr}: {out}")
        return out
    except Exception as e:
        core.log(f"dispatch {expr}: {e}")
        return str(e)


def lua_str(s: str) -> str:
    return json.dumps(s)  # a JSON string is a valid Lua string literal for our inputs


def win(addr: str) -> str:
    return lua_str("address:" + addr)


def register_rule(width: int) -> None:
    """A runtime window rule so the panel maps floating instead of first tiling.
    Not saved anywhere: it's gone after a config reload, and set again on show."""
    try:
        subprocess.run(["hyprctl", "eval",
                        'hl.window_rule({ name = "craft-claude-panel", match = { class = "^(craft-claude)$" }, '
                        f'float = true, size = "{int(width)} 800" }})'],
                       capture_output=True, text=True, timeout=3)
    except Exception as e:
        core.log(f"window rule: {e}")


def _close(a: Rect, b: Rect, tol: int = 2) -> bool:
    return all(abs(x - y) <= tol for x, y in ((a.x, b.x), (a.y, b.y), (a.w, b.w), (a.h, b.h)))


def dock_steps(panel: dict, target: dict, p: Plan) -> list[str]:
    """The dispatchers that bring the panel (and a narrowed app) to plan p.
    Empty when everything is in place already, so polling is cheap. Hyprland
    keeps a floating window's centre when resizing it, so every resize is
    followed by an explicit move."""
    out = []
    pw, aw = win(panel["address"]), win(target["address"])
    if p.app is not None and not _close(rect_of(target), p.app):
        out.append(f"hl.dsp.window.resize({{ x = {p.app.w}, y = {p.app.h}, window = {aw} }})")
        out.append(f"hl.dsp.window.move({{ x = {p.app.x}, y = {p.app.y}, window = {aw} }})")
    if not panel.get("floating"):
        out.append(f'hl.dsp.window.float({{ action = "enable", window = {pw} }})')
    ws = target.get("workspace") or {}
    if (panel.get("workspace") or {}).get("id") != ws.get("id"):
        name = ws.get("name") or str(ws.get("id"))
        dest = name if name.startswith("special:") else str(ws.get("id"))
        out.append(f"hl.dsp.window.move({{ workspace = {lua_str(dest)}, follow = false, window = {pw} }})")
    if out or not _close(rect_of(panel), p.panel):
        out.append(f"hl.dsp.window.resize({{ x = {p.panel.w}, y = {p.panel.h}, window = {pw} }})")
        out.append(f"hl.dsp.window.move({{ x = {p.panel.x}, y = {p.panel.y}, window = {pw} }})")
    return out


def event_socket_path() -> str | None:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    run = os.environ.get("XDG_RUNTIME_DIR")
    if not sig or not run:
        return None
    return os.path.join(run, "hypr", sig, ".socket2.sock")


class Docker:
    """Keeps the panel beside the most recently focused craft window."""

    def __init__(self, pid: int, on_anchor: Callable[[dict | None], None] | None = None,
                 cfg_fn=core.config):
        self.pid = pid
        self.cfg_fn = cfg_fn
        self.on_anchor = on_anchor or (lambda c: None)
        self.visible = False
        self.anchor: dict | None = None
        self.narrowed: dict[str, tuple[int, int, int]] = {}  # app address -> (narrowed w, original w, original x)
        self.lock = threading.RLock()
        self._wake = threading.Event()
        threading.Thread(target=self._events, daemon=True).start()
        threading.Thread(target=self._poll, daemon=True).start()

    # ---- queries

    def clients(self) -> list:
        return apps.hyprctl_json("clients") or []

    def panel_client(self, clients: list) -> dict | None:
        mine = [c for c in clients if c.get("pid") == self.pid and c.get("class") == PANEL_CLASS]
        return mine[0] if mine else None

    # ---- docking

    def dock(self, clients: list | None = None) -> None:
        with self.lock:
            if not self.visible:
                return
            clients = self.clients() if clients is None else clients
            panel = self.panel_client(clients)
            target = apps.focused_craft(clients)
            if panel is None:
                return
            if target is None:
                self._set_anchor(None)
                return
            if self.anchor and self.anchor.get("address") != target.get("address"):
                self.restore(self.anchor.get("address"), clients)
            self._set_anchor(target)
            mons = {m["id"]: m for m in apps.hyprctl_json("monitors") or []}
            mon = mons.get(target.get("monitor"))
            if mon is None:
                return
            cfg = self.cfg_fn()
            p = plan(rect_of(target), bool(target.get("floating")), usable_area(mon),
                     int(cfg["panel_width"]), int(cfg["panel_gap"]), int(cfg["min_app_width"]))
            if p.app is not None:
                old = self.narrowed.get(target["address"])
                self.narrowed[target["address"]] = (p.app.w, old[1] if old else target["size"][0],
                                                    old[2] if old else target["at"][0])
            for expr in dock_steps(panel, target, p):
                dispatch(expr)

    def restore(self, addr: str | None, clients: list | None = None) -> None:
        """Give a narrowed app its width (and place) back, if the user hasn't resized it since."""
        if not addr or addr not in self.narrowed:
            return
        narrowed_w, orig_w, orig_x = self.narrowed.pop(addr)
        clients = self.clients() if clients is None else clients
        c = next((c for c in clients if c.get("address") == addr), None)
        if c and c.get("floating") and abs(c["size"][0] - narrowed_w) <= 2:
            dispatch(f"hl.dsp.window.resize({{ x = {orig_w}, y = {c['size'][1]}, window = {win(addr)} }})")
            dispatch(f"hl.dsp.window.move({{ x = {orig_x}, y = {c['at'][1]}, window = {win(addr)} }})")

    def _set_anchor(self, c: dict | None) -> None:
        if (c or {}).get("address") != (self.anchor or {}).get("address") or c != self.anchor:
            self.anchor = c
            self.on_anchor(c)

    def show(self) -> None:
        with self.lock:
            self.visible = True
        self._wake.set()

    def hide(self) -> None:
        with self.lock:
            self.visible = False
            if self.anchor:
                self.restore(self.anchor.get("address"))

    # ---- following focus

    def _events(self) -> None:
        path = event_socket_path()
        while path:
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(path)
                buf = b""
                while True:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        ev = line.split(b">>", 1)[0]
                        if ev in (b"activewindowv2", b"closewindow", b"movewindowv2", b"changefloatingmode",
                                  b"fullscreen", b"workspacev2"):
                            self._wake.set()
            except OSError:
                pass
            time.sleep(2)

    def _poll(self) -> None:
        while True:
            self._wake.wait(0.8)
            self._wake.clear()
            if self.visible:
                try:
                    self.dock()
                except Exception as e:
                    core.log(f"dock: {e}")
