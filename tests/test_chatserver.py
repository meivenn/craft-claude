"""The panel's server: guards, state, modes, SSE streaming and permission cards,
with a fake `claude` run and a fake app inspector (no apps or Claude needed)."""

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import helpers
from craftclaude import apps, chatserver, core


class FakeInspector:
    def __init__(self, live=True):
        self.live = live
        self.cache = {}

    def inspect(self, app, max_age=1.5):
        return {"live": self.live, "title": "Deck", "line": "Slide 2 of 3", "detail": "Slide 2 of 3",
                "raw": {"slides": [1, 2, 3]}, "path": None}

    def peek(self, app, max_age=30):
        return None

    def read_only_tools(self, app):
        return ["inspect_document", "go_to_slide"]

    def close(self):
        pass


class FakeRun:
    """Stands in for core.run_claude: streams a reply and, like Claude Code with
    --permission-prompt-tool, asks approver-style for each tool in `tools`."""

    def __init__(self, tools=(), url_box=None):
        self.tools = list(tools)
        self.calls = []
        self.decisions = []

    def __call__(self, prompt, system, app, session_id=None, allow_edit=False, read_only=None, cfg=None,
                 procs=None, on_event=None, approval=None):
        self.calls.append(dict(prompt=prompt, system=system, app=app, session_id=session_id,
                               allow_edit=allow_edit, read_only=read_only, approval=approval))
        on_event({"type": "tool", "name": "inspect_document"})
        for tool, args in self.tools:
            on_event({"type": "tool", "name": tool})
            if approval:
                req = urllib.request.Request(approval[0], json.dumps({"tool_name": f"mcp__{app}__{tool}",
                                                                      "input": args}).encode(),
                                             {"X-Token": approval[1], "Content-Type": "application/json"},
                                             method="POST")
                self.decisions.append(json.loads(urllib.request.urlopen(req, timeout=10).read())["behavior"])
        on_event({"type": "delta", "text": "Done."})
        return core.Answer(text="Done.", session_id=f"sess-{len(self.calls)}")


def make(run=None, app="deckcraft", live=True):
    target = (apps.APPS[app], helpers.client(f"ai.storyteller.{app}", title="DeckCraft"))
    state = chatserver.ChatState(target_fn=lambda: target, inspector=FakeInspector(live), run=run or FakeRun())
    return chatserver.ChatServer(state)


def call(srv, path, body=None, token=True, host=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Token"] = srv.token
    if host:
        headers["Host"] = host
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", headers=headers,
                                 data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read()


def stream(srv, body, answer=None):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}/api/send", json.dumps(body).encode(),
                                 {"X-Token": srv.token, "Content-Type": "application/json"}, method="POST")
    events = []
    with urllib.request.urlopen(req, timeout=20) as r:
        for line in r:
            line = line.decode()
            if not line.startswith("data: "):
                continue
            ev = json.loads(line[6:])
            events.append(ev)
            if ev["type"] == "permission":
                threading.Thread(target=call, args=(srv, "/api/permission/answer",
                                                    {"id": ev["id"], "decision": answer(ev)})).start()
    return events


class Guards(unittest.TestCase):
    def setUp(self):
        self.srv = make()
        self.addCleanup(self.srv.close)

    def test_page_needs_token(self):
        self.assertEqual(call(self.srv, "/?t=wrong", token=False)[0], 403)
        code, body = call(self.srv, f"/?t={self.srv.token}", token=False)
        self.assertEqual(code, 200)
        self.assertIn(b"chat.js", body)

    def test_api_needs_token_and_loopback_host(self):
        self.assertEqual(call(self.srv, "/api/state", token=False)[0], 403)
        self.assertEqual(call(self.srv, "/api/state", host="evil.example:80")[0], 403)
        self.assertEqual(call(self.srv, "/api/mode", {"mode": "auto"}, token=False)[0], 403)

    def test_assets_and_logo(self):
        self.assertEqual(call(self.srv, "/assets/chat.css", token=False)[0], 200)
        self.assertEqual(call(self.srv, "/assets/../../craftclaude/core.py", token=False)[0], 404)
        self.assertEqual(call(self.srv, "/logo", token=False)[0], 200)
        self.assertEqual(call(self.srv, "/logo?state=thinking", token=False)[0], 200)


class State(unittest.TestCase):
    def test_state_names_the_app_and_document(self):
        srv = make()
        self.addCleanup(srv.close)
        code, body = call(srv, "/api/state")
        s = json.loads(body)
        self.assertEqual(code, 200)
        self.assertEqual(s["doc"]["app"], "deckcraft")
        self.assertEqual(s["doc"]["title"], "Deck")
        self.assertEqual(s["doc"]["line"], "Live · Slide 2 of 3")
        self.assertEqual(s["mode"], "ask")

    def test_fast_state_skips_the_app(self):
        srv = make()
        self.addCleanup(srv.close)
        srv.state.inspector.inspect = None          # must not be called
        with mock.patch.object(chatserver.apps, "is_live", lambda app: False):
            s = json.loads(call(srv, "/api/state?fast=1")[1])
        self.assertEqual((s["doc"]["app"], s["doc"]["line"]), ("deckcraft", "Headless"))

    def test_wait_returns_when_the_docked_window_changes(self):
        srv = make()
        self.addCleanup(srv.close)
        v = json.loads(call(srv, "/api/wait?v=-1")[1])["v"]      # current version, at once
        threading.Timer(0.2, lambda: setattr(srv.state, "anchor", {"address": "0x2", "title": "B"})).start()
        t0 = time.monotonic()
        v2 = json.loads(call(srv, f"/api/wait?v={v}")[1])["v"]
        self.assertNotEqual(v2, v)
        self.assertLess(time.monotonic() - t0, 2)
        srv.state.anchor = {"address": "0x2", "title": "B", "focusHistoryID": 3}   # same window: no bump
        self.assertEqual(srv.state.anchor_version, v2)
        self.assertEqual(srv.state.wait_anchor(v2, timeout=0.05), v2)

    def test_no_app(self):
        state = chatserver.ChatState(target_fn=lambda: (None, None), inspector=FakeInspector(), run=FakeRun())
        srv = chatserver.ChatServer(state)
        self.addCleanup(srv.close)
        s = json.loads(call(srv, "/api/state")[1])
        self.assertIsNone(s["doc"]["app"])
        self.assertEqual(call(srv, "/api/send", {"message": "hi"})[0], 409)

    def test_mode(self):
        srv = make()
        self.addCleanup(srv.close)
        self.assertEqual(call(srv, "/api/mode", {"mode": "bogus"})[0], 400)
        self.assertEqual(call(srv, "/api/mode", {"mode": "chat"})[0], 200)
        self.assertEqual(json.loads(call(srv, "/api/state")[1])["mode"], "chat")


class Sending(unittest.TestCase):
    def test_ask_mode_card_allow(self):
        run = FakeRun(tools=[("add_slide", {"layout": "titleAndContent", "title": "Hi"})])
        srv = make(run)
        self.addCleanup(srv.close)
        evs = stream(srv, {"message": "add a slide", "app": "deckcraft", "options": {"mode": "ask"}},
                     answer=lambda ev: "allow")
        types = [e["type"] for e in evs]
        self.assertEqual(types[0], "start")
        self.assertIn("permission", types)
        card = next(e for e in evs if e["type"] == "permission")
        self.assertEqual(card["title"], "Add a title and content slide")
        self.assertEqual(card["always_label"], "Always allow adding slides")
        self.assertEqual(next(e for e in evs if e["type"] == "permission_done")["decision"], "allow")
        self.assertEqual(evs[-1], {"type": "done", "text": "Done."})
        self.assertEqual(run.decisions, ["allow"])
        tool = next(e for e in evs if e["type"] == "tool")
        self.assertEqual(tool["label"], "Looking at the presentation…")
        c = run.calls[0]
        self.assertTrue(c["allow_edit"])
        self.assertEqual(c["read_only"], ["inspect_document", "go_to_slide"])
        self.assertIsNotNone(c["approval"])
        self.assertTrue(c["prompt"].startswith("[DeckCraft, live"))
        self.assertIn("Where the user is: Slide 2 of 3", c["prompt"])
        self.assertIn("drive the DeckCraft window", c["system"])
        self.assertIn("approve each change", c["system"])

    def test_deny_then_always(self):
        run = FakeRun(tools=[("set_text", {"id": 3, "text": "x"})])
        srv = make(run)
        self.addCleanup(srv.close)
        stream(srv, {"message": "a", "app": "deckcraft"}, answer=lambda ev: "deny")
        stream(srv, {"message": "b", "app": "deckcraft"}, answer=lambda ev: "always")
        evs = stream(srv, {"message": "c", "app": "deckcraft"}, answer=lambda ev: "deny")
        self.assertEqual(run.decisions, ["deny", "allow", "allow"])
        self.assertNotIn("permission", [e["type"] for e in evs])   # always-allowed: no card
        # sessions continue per app; New chat forgets them and the always-allows
        self.assertEqual(run.calls[1]["session_id"], "sess-1")
        call(srv, "/api/new", {"app": "deckcraft"})
        stream(srv, {"message": "d", "app": "deckcraft"}, answer=lambda ev: "deny")
        self.assertIsNone(run.calls[-1]["session_id"])
        self.assertEqual(run.decisions[-1], "deny")

    def test_auto_and_chat_modes(self):
        run = FakeRun(tools=[("add_slide", {})])
        srv = make(run)
        self.addCleanup(srv.close)
        call(srv, "/api/mode", {"mode": "auto"})
        evs = stream(srv, {"message": "a", "app": "deckcraft", "options": {"mode": "auto"}})
        self.assertNotIn("permission", [e["type"] for e in evs])
        self.assertIsNone(run.calls[0]["approval"])
        self.assertTrue(run.calls[0]["allow_edit"])
        stream(srv, {"message": "b", "app": "deckcraft", "options": {"mode": "chat"}})
        self.assertFalse(run.calls[1]["allow_edit"])
        self.assertIn("cannot change anything", run.calls[1]["system"])

    def test_headless_prompt_and_whole_doc(self):
        run = FakeRun()
        srv = make(run, app="pdfcraft", live=False)
        self.addCleanup(srv.close)
        stream(srv, {"message": "a", "app": "pdfcraft", "options": {"document": True}})
        c = run.calls[0]
        self.assertEqual(c["app"], "pdfcraft")
        self.assertIn("headless", c["prompt"])
        self.assertIn('"slides": [1, 2, 3]', c["prompt"])
        self.assertIn("NOT change the window", c["system"])

    def test_page_app_wins_over_focus(self):
        run = FakeRun()
        srv = make(run, app="deckcraft")
        self.addCleanup(srv.close)
        stream(srv, {"message": "a", "app": "gridcraft"})
        self.assertEqual(run.calls[0]["app"], "gridcraft")

    def test_permission_for_another_server_is_denied(self):
        srv = make()
        self.addCleanup(srv.close)
        code, body = call(srv, "/api/permission", {"tool_name": "mcp__deckcraft__add_slide", "input": {}})
        self.assertEqual(json.loads(body)["behavior"], "deny")   # nothing is being answered


class ClaudeCommand(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(core.DEFAULTS, mcp_command=sys.executable)

    def test_ask(self):
        cmd = core.build_command("claude", "deckcraft", "SYS", allow_edit=True, read_only=["inspect_document"],
                                 cfg=self.cfg, streaming=True, approval=("http://x", "tok"))
        mcp = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]
        self.assertEqual(mcp["deckcraft"]["args"], ["deckcraft"])
        self.assertEqual(mcp["craftclaude"]["env"], {"CRAFTCLAUDE_URL": "http://x", "CRAFTCLAUDE_TOKEN": "tok"})
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__deckcraft__inspect_document")
        self.assertEqual(cmd[cmd.index("--permission-prompt-tool") + 1], "mcp__craftclaude__approve")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertIn("stream-json", cmd)

    def test_auto_and_chat(self):
        cmd = core.build_command("claude", "pdfcraft", "S", allow_edit=True, read_only=[], cfg=self.cfg,
                                 streaming=False, session_id="abc")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__pdfcraft")
        self.assertNotIn("--permission-prompt-tool", cmd)
        self.assertEqual(cmd[cmd.index("--resume") + 1], "abc")
        cmd = core.build_command("claude", "pdfcraft", "S", allow_edit=False, read_only=[], cfg=self.cfg,
                                 streaming=False)
        self.assertNotIn("--mcp-config", cmd)

    def test_stream_events(self):
        out = []
        line = json.dumps({"type": "stream_event", "event": {"type": "content_block_start",
                                                             "content_block": {"type": "tool_use",
                                                                               "name": "mcp__gridcraft__set_cell"}}})
        core._forward(line, out.append)
        core._forward(json.dumps({"type": "stream_event", "event": {
            "type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}}}), out.append)
        core._forward("not json", out.append)
        self.assertEqual(out, [{"type": "tool", "name": "set_cell"}, {"type": "delta", "text": "hi"}])

    def test_parse_result(self):
        ok = core.parse_result(['{"type":"system"}\n', '{"type":"result","result":" hi ","session_id":"s"}\n'],
                               "", 0, True)
        self.assertEqual((ok.text, ok.session_id, ok.error), ("hi", "s", None))
        bad = core.parse_result([], "boom", 1, True)
        self.assertEqual(bad.error, "boom")
        err = core.parse_result(['{"type":"result","is_error":true,"result":"nope"}'], "", 1, True)
        self.assertEqual(err.error, "nope")


class Approver(unittest.TestCase):
    """approver.py against a stand-in for /api/permission."""

    def run_approver(self, behavior, token_ok=True):
        seen = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                seen["token"] = self.headers.get("X-Token")
                seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                body = json.dumps({"behavior": behavior}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        env = dict(os.environ, CRAFTCLAUDE_URL=f"http://127.0.0.1:{httpd.server_address[1]}/api/permission",
                   CRAFTCLAUDE_TOKEN="tok")
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "approve", "arguments": {
                    "tool_name": "mcp__deckcraft__add_slide", "input": {"title": "x"}}}}]
        p = subprocess.run([sys.executable, os.path.join(helpers.ROOT, "craftclaude", "approver.py")],
                           input="".join(json.dumps(m) + "\n" for m in msgs), capture_output=True, text=True,
                           env=env, timeout=10)
        replies = [json.loads(line) for line in p.stdout.splitlines()]
        return replies, seen

    def test_allow_and_deny(self):
        replies, seen = self.run_approver("allow")
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])
        self.assertEqual(replies[1]["result"]["tools"][0]["name"], "approve")
        decision = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertEqual(decision, {"behavior": "allow", "updatedInput": {"title": "x"}})
        self.assertEqual(seen["token"], "tok")
        self.assertEqual(seen["body"]["tool_name"], "mcp__deckcraft__add_slide")
        replies, _ = self.run_approver("deny")
        self.assertEqual(json.loads(replies[2]["result"]["content"][0]["text"])["behavior"], "deny")


class Context(unittest.TestCase):
    def test_context_block(self):
        app = apps.APPS["gridcraft"]
        info = {"live": True, "title": "", "path": "/h/b.xlsx", "detail": "sheet S, selection A1", "raw": {"x": "y" * 50}}
        s = chatserver.context_block(app, info, "Budget", True, True, 20)
        self.assertTrue(s.startswith("[GridCraft, live (your tools act on the open window): Budget (/h/b.xlsx)]"))
        self.assertIn("Where the user is: sheet S, selection A1", s)
        self.assertIn("[truncated", s)
        s = chatserver.context_block(app, {"live": False, "error": "no"}, "", False, False, 100)
        self.assertEqual(s, "[GridCraft, headless (your tools don't touch the open window)]\n"
                            "(Couldn't read the app's state: no)")


if __name__ == "__main__":
    unittest.main()
