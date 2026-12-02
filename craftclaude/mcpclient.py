"""A small MCP client over stdio (standard library only).

The panel keeps one per craft app to read what the header shows (document name,
current slide, sheet...) and which tools are read-only. It talks to the same
MCP server Claude gets (craft-mcp), so the panel never handles the apps'
control ports or tokens itself."""

from __future__ import annotations

import json
import queue
import subprocess
import threading


class McpError(RuntimeError):
    pass


class McpClient:
    def __init__(self, cmd: list[str], timeout: float = 8.0):
        self.cmd = cmd
        self.timeout = timeout
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        self._next = 0
        self._waiting: dict[int, queue.Queue] = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        init = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "craft-claude", "version": "1.0"}})
        self.server_info = init.get("serverInfo") or {}
        self.instructions = init.get("instructions") or ""
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._tools: list[dict] | None = None

    # ---- plumbing

    def _send(self, msg: dict) -> None:
        with self._lock:
            if self.proc.poll() is not None:
                raise McpError("MCP server exited")
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()

    def _read(self) -> None:
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            q = self._waiting.get(msg.get("id")) if "id" in msg else None
            if q is not None:
                q.put(msg)
        for q in list(self._waiting.values()):
            q.put({"error": {"message": "MCP server exited"}})

    def request(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        with self._lock:
            self._next += 1
            mid = self._next
        q: queue.Queue = queue.Queue()
        self._waiting[mid] = q
        try:
            self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})
            try:
                msg = q.get(timeout=timeout or self.timeout)
            except queue.Empty:
                raise McpError(f"{method} timed out") from None
        finally:
            self._waiting.pop(mid, None)
        if "error" in msg:
            raise McpError((msg["error"] or {}).get("message") or "MCP error")
        return msg.get("result") or {}

    # ---- MCP

    def tools(self) -> list[dict]:
        if self._tools is None:
            self._tools = self.request("tools/list").get("tools") or []
        return self._tools

    def call(self, name: str, args: dict | None = None, timeout: float | None = None):
        """Call a tool; returns its JSON result (or text). Raises McpError on tool errors."""
        res = self.request("tools/call", {"name": name, "arguments": args or {}}, timeout)
        texts = [c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text"]
        text = "\n".join(texts)
        if res.get("isError"):
            raise McpError(text or f"{name} failed")
        if res.get("structuredContent") is not None:
            return res["structuredContent"]
        try:
            return json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return text

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(timeout=2)
        except Exception:
            pass
