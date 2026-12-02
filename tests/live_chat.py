#!/usr/bin/env python3
"""Manual end-to-end check (needs `claude` and the craft CLIs): start the panel's
server, send one message about APP and answer every permission card with Allow.

    python3 tests/live_chat.py pdfcraft "Open ~/x.pdf and tell me the text on page 1" [ask|auto|chat]
"""
import json
import os
import sys
import threading
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from craftclaude.chatserver import ChatServer  # noqa: E402


def main():
    app, message = sys.argv[1], sys.argv[2]
    mode = sys.argv[3] if len(sys.argv) > 3 else "ask"
    srv = ChatServer()
    base = f"http://127.0.0.1:{srv.port}"
    hdr = {"X-Token": srv.token, "Content-Type": "application/json"}

    def post(path, body):
        req = urllib.request.Request(base + path, json.dumps(body).encode(), hdr, method="POST")
        return urllib.request.urlopen(req, timeout=900)

    r = post("/api/send", {"message": message, "app": app, "options": {"mode": mode}})
    buf = b""
    for chunk in iter(lambda: r.read1(4096), b""):
        buf += chunk
        while b"\n\n" in buf:
            line, buf = buf.split(b"\n\n", 1)
            ev = json.loads(line[6:])
            if ev["type"] == "delta":
                print(ev["text"], end="", flush=True)
            elif ev["type"] == "permission":
                print(f"\n[card] {ev['title']}\n{ev['detail']}\n[allow]", flush=True)
                threading.Thread(target=post, args=("/api/permission/answer",
                                                    {"id": ev["id"], "decision": "allow"})).start()
            elif ev["type"] in ("tool", "start", "permission_done", "error"):
                print(f"\n[{ev['type']}] {json.dumps({k: v for k, v in ev.items() if k != 'type'})}", flush=True)
    srv.close()


if __name__ == "__main__":
    main()
