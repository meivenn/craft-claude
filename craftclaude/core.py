"""Shared pieces: config, logging and running `claude -p` with a craft app's
MCP server. Adapted from the Claude LibreOffice extension (claudelo/core.py)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import traceback
from dataclasses import dataclass
from typing import Callable

HOME = os.path.expanduser("~")
CONFIG_PATH = os.path.join(HOME, ".config", "craft-claude", "config.json")
LOG_PATH = os.path.join(HOME, ".cache", "craft-claude", "log.txt")
BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")
DEFAULTS: dict = {
    "claude": None,                    # path to the claude CLI (auto-detected)
    "model": None,                     # e.g. "claude-sonnet-5-5" for faster answers
    "mcp_command": os.path.join(BIN, "craft-mcp"),  # run as: <mcp_command> <app>
    "timeout": 600,
    "max_doc_chars": 60000,
    "panel_width": 420,                # logical pixels
    "panel_gap": 6,
    "min_app_width": 640,              # never shrink a floating app below this
    "button": True,                    # the floating button over the craft app
    "button_size": 34,
    "button_offset": [12, 40],         # from the app's top-right corner (right, down)
    "history": True,                   # keep chats in ~/.local/share/craft-claude/history
}


def config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH) as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"bad config {CONFIG_PATH}: {e}")
    return cfg


def log(msg: str) -> None:
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except Exception:
        pass


def find_claude(cfg: dict) -> str:
    cands = [cfg.get("claude"), shutil.which("claude"),
             f"{HOME}/.local/bin/claude", f"{HOME}/.claude/local/claude",
             "/usr/local/bin/claude", "/usr/bin/claude"]
    for c in cands:
        if c and os.path.isfile(os.path.expanduser(c)) and os.access(os.path.expanduser(c), os.X_OK):
            return os.path.expanduser(c)
    raise RuntimeError("Couldn't find the `claude` command. Set its path in " + CONFIG_PATH)


def mcp_command(cfg: dict, app: str) -> list[str]:
    """The command that runs `app`'s MCP server (craft-mcp picks live or headless)."""
    cmd = os.path.expanduser(cfg.get("mcp_command") or DEFAULTS["mcp_command"])
    if not os.path.exists(cmd) and not shutil.which(cmd):
        raise RuntimeError(f"MCP launcher not found at {cmd} (set mcp_command in {CONFIG_PATH}).")
    return [cmd, app]


@dataclass
class Answer:
    text: str = ""
    session_id: str | None = None
    error: str | None = None


def build_command(exe: str, app: str, system: str, *, allow_edit: bool, read_only: list[str],
                  cfg: dict, streaming: bool, session_id: str | None = None,
                  approval: tuple[str, str] | None = None) -> list[str]:
    """The `claude -p` command line. Kept separate from run_claude so it can be tested."""
    fmt = ["--output-format", "stream-json", "--verbose", "--include-partial-messages"] if streaming \
        else ["--output-format", "json"]
    cmd = [exe, "-p", *fmt, "--permission-mode", "default",
           "--system-prompt", system, "--tools", "", "--strict-mcp-config"]
    if allow_edit:
        server = mcp_command(cfg, app)
        mcp = {"mcpServers": {app: {"type": "stdio", "command": server[0], "args": server[1:]}}}
        if approval:
            mcp["mcpServers"]["craftclaude"] = {
                "type": "stdio", "command": shutil.which("python3") or "/usr/bin/python3",
                "args": [os.path.join(os.path.dirname(os.path.abspath(__file__)), "approver.py")],
                "env": {"CRAFTCLAUDE_URL": approval[0], "CRAFTCLAUDE_TOKEN": approval[1]}}
            allowed = ",".join(f"mcp__{app}__{t}" for t in read_only)
            cmd += ["--mcp-config", json.dumps(mcp)]
            if allowed:
                cmd += ["--allowedTools", allowed]
            cmd += ["--disallowedTools", "mcp__craftclaude__approve",
                    "--permission-prompt-tool", "mcp__craftclaude__approve"]
        else:
            cmd += ["--mcp-config", json.dumps(mcp), "--allowedTools", f"mcp__{app}"]
    if session_id:
        cmd += ["--resume", session_id]
    if cfg.get("model"):
        cmd += ["--model", cfg["model"]]
    return cmd


def run_claude(prompt: str, system: str, app: str, session_id: str | None = None,
               allow_edit: bool = False, read_only: list[str] | None = None,
               cfg: dict | None = None, procs: list | None = None,
               on_event: Callable[[dict], None] | None = None,
               approval: tuple[str, str] | None = None) -> Answer:
    """Run `claude -p` and return its answer. Blocking: call from a worker thread.
    With allow_edit, Claude gets only `app`'s MCP server. With approval=(url, token)
    only the read-only tools are pre-approved and anything else is put to the user
    through approver.py. With on_event the answer streams (see _forward)."""
    cfg = cfg or config()
    try:
        exe = find_claude(cfg)
        cmd = build_command(exe, app, system, allow_edit=allow_edit, read_only=read_only or [],
                            cfg=cfg, streaming=on_event is not None, session_id=session_id,
                            approval=approval)
        workdir = os.path.join(HOME, ".cache", "craft-claude", "work")
        os.makedirs(workdir, exist_ok=True)
        env = dict(os.environ)
        env["PATH"] = env.get("PATH", "/usr/bin:/bin") + f":{HOME}/.local/bin"
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             cwd=workdir, env=env, text=True, start_new_session=True)
        if procs is not None:
            procs.append(p)
        killer = threading.Timer(float(cfg["timeout"]), p.kill)
        killer.start()
        try:
            if on_event is None:
                out, err = p.communicate(prompt)
                lines = [out]
            else:
                p.stdin.write(prompt)
                p.stdin.close()
                lines = []
                for line in p.stdout:
                    lines.append(line)
                    _forward(line, on_event, app)
                err = p.stderr.read()
                p.wait()
        finally:
            killer.cancel()
            if procs is not None and p in procs:
                procs.remove(p)
        if p.returncode is not None and p.returncode < 0:
            return Answer(error="Stopped.")
        return parse_result(lines, err, p.returncode, streaming=on_event is not None)
    except Exception as e:
        log("run_claude: " + traceback.format_exc())
        return Answer(error=str(e))


def parse_result(lines: list[str], err: str, returncode, streaming: bool) -> Answer:
    data = None
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("type") == "result" or not streaming:
            data = d
            break
    if data is None:
        msg = (err or "".join(lines)).strip()[-800:] or f"claude exited with code {returncode}"
        log(f"claude failed: {msg}")
        return Answer(error=msg)
    text = (data.get("result") or "").strip()
    if data.get("is_error"):
        return Answer(error=text or "Claude returned an error.", session_id=data.get("session_id"))
    return Answer(text=text, session_id=data.get("session_id"))


def _forward(line: str, on_event: Callable[[dict], None], app: str = "") -> None:
    """Turn one stream-json line into a simple event."""
    try:
        e = json.loads(line)
    except json.JSONDecodeError:
        return
    if e.get("type") != "stream_event":
        return
    ev = e.get("event", {})
    if ev.get("type") == "content_block_delta" and ev.get("delta", {}).get("type") == "text_delta":
        on_event({"type": "delta", "text": ev["delta"]["text"]})
    elif ev.get("type") == "content_block_start":
        block = ev.get("content_block", {})
        if block.get("type") == "tool_use":
            name = block.get("name", "")
            if name.startswith("mcp__"):
                name = name.split("__", 2)[-1]
            on_event({"type": "tool", "name": name})
        elif block.get("type") == "text":
            on_event({"type": "block"})
