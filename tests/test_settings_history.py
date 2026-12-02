import json
import os
import unittest

import helpers
from craftclaude import core, history, settings
from test_chatserver import FakeRun, call, make


def clean():
    for p in (core.CONFIG_PATH,):
        if os.path.exists(p):
            os.remove(p)
    if os.path.isdir(history.HISTORY_DIR):
        for n in os.listdir(history.HISTORY_DIR):
            os.remove(os.path.join(history.HISTORY_DIR, n))


class Settings(unittest.TestCase):
    def setUp(self):
        clean()
        self.addCleanup(clean)

    def test_defaults_and_save(self):
        self.assertEqual(settings.current()["panel_width"], 420)
        v = settings.save({"panel_width": "500", "window.theme": "dark", "model": "claude-haiku-5-5"})
        self.assertEqual((v["panel_width"], v["window.theme"]), (500, "dark"))
        with open(core.CONFIG_PATH) as f:
            data = json.load(f)
        self.assertEqual(data, {"panel_width": 500, "window": {"theme": "dark"}, "model": "claude-haiku-5-5"})
        self.assertEqual(core.config()["panel_width"], 500)

    def test_default_values_remove_the_key_and_others_are_kept(self):
        with open(core.CONFIG_PATH, "w") as f:
            json.dump({"window": {"logo": "~/me.png", "theme": "dark"}, "mcp_command": "x"}, f)
        settings.save({"window.theme": "auto", "window.colors.accent": "#112233"})
        with open(core.CONFIG_PATH) as f:
            data = json.load(f)
        self.assertEqual(data, {"window": {"logo": "~/me.png", "colors": {"accent": "#112233"},
                                           "colors_dark": {"accent": "#112233"}}, "mcp_command": "x"})
        settings.reset()
        with open(core.CONFIG_PATH) as f:
            self.assertEqual(json.load(f), {"window": {"logo": "~/me.png"}, "mcp_command": "x"})

    def test_bad_values_change_nothing(self):
        for changes in ({"panel_width": 50}, {"window.theme": "pink"}, {"button": "yes"},
                        {"window.colors.accent": "red"}, {"model": "rm -rf"}, {"claude": "/bin/sh"},
                        {"panel_width": 500, "timeout": 1}):
            with self.assertRaises(ValueError, msg=changes):
                settings.save(changes)
        self.assertFalse(os.path.exists(core.CONFIG_PATH))


class History(unittest.TestCase):
    def setUp(self):
        clean()
        self.addCleanup(clean)

    def test_chat_files(self):
        c = history.create("deckcraft", "Make   a title slide " + "x" * 100)
        self.assertTrue(c["title"].startswith("Make a title slide"))
        self.assertTrue(c["title"].endswith("…"))
        history.add(c["id"], {"role": "user", "text": "hi"})
        history.add(c["id"], {"role": "assistant", "parts": [{"md": "hello"}]}, "sess-1")
        got = history.get(c["id"])
        self.assertEqual((len(got["messages"]), got["session_id"]), (2, "sess-1"))
        self.assertEqual(os.stat(os.path.join(history.HISTORY_DIR, c["id"] + ".json")).st_mode & 0o777, 0o600)
        self.assertEqual([x["count"] for x in history.listing()], [1])
        self.assertIsNone(history.get("../../etc/passwd"))      # ids are checked, never a path
        with self.assertRaises(ValueError):
            history.delete("../x")
        self.assertTrue(history.delete(c["id"]))
        self.assertEqual(history.listing(), [])

    def test_recorder_keeps_text_and_cards_in_order(self):
        r = history.Recorder()
        for ev in ({"type": "delta", "text": "Adding it."}, {"type": "permission", "id": "a", "title": "Add a slide"},
                   {"type": "permission_done", "id": "a", "decision": "allow"},
                   {"type": "block"}, {"type": "delta", "text": "Done."}):
            r.event(ev)
        self.assertEqual(r.message("Done.")["parts"],
                         [{"md": "Adding it."}, {"card": "Add a slide", "decision": "allow"}, {"md": "Done."}])
        self.assertEqual(history.Recorder().message("only final")["parts"], [{"md": "only final"}])


class Endpoints(unittest.TestCase):
    def setUp(self):
        clean()
        self.addCleanup(clean)

    def test_chats_are_saved_listed_and_reopened(self):
        srv = make(FakeRun())
        self.addCleanup(srv.close)
        call(srv, "/api/send", {"message": "long prompt", "shown": "Short", "app": "deckcraft"})
        call(srv, "/api/send", {"message": "again", "app": "deckcraft"})
        chats = json.loads(call(srv, "/api/history")[1])["chats"]
        self.assertEqual(len(chats), 1)
        self.assertEqual((chats[0]["title"], chats[0]["count"], chats[0]["app_name"]), ("Short", 2, "DeckCraft"))
        chat = json.loads(call(srv, f"/api/history/get?id={chats[0]['id']}")[1])
        self.assertEqual([m["role"] for m in chat["messages"]], ["user", "assistant", "user", "assistant"])
        self.assertEqual(chat["messages"][1]["parts"][-1]["md"].strip() != "", True)
        # a new chat starts a second file; reopening the first resumes its session
        call(srv, "/api/new", {"app": "deckcraft"})
        self.assertNotIn("deckcraft", srv.state.sessions)
        call(srv, "/api/send", {"message": "third", "app": "deckcraft"})
        self.assertEqual(len(json.loads(call(srv, "/api/history")[1])["chats"]), 2)
        code, body = call(srv, "/api/history/open", {"id": chats[0]["id"]})
        self.assertEqual(code, 200)
        self.assertEqual(srv.state.chats["deckcraft"], chats[0]["id"])
        self.assertEqual(srv.state.sessions.get("deckcraft"), chat["session_id"])
        self.assertEqual(call(srv, "/api/history/delete", {"id": chats[0]["id"]})[0], 200)
        self.assertNotIn("deckcraft", srv.state.chats)
        self.assertEqual(json.loads(call(srv, "/api/history/clear", {})[1])["deleted"], 1)
        self.assertEqual(call(srv, "/api/history/open", {"id": "nope"})[0], 404)

    def test_history_off(self):
        settings.save({"history": False})
        srv = make(FakeRun())
        self.addCleanup(srv.close)
        call(srv, "/api/send", {"message": "hi", "app": "deckcraft"})
        self.assertEqual(json.loads(call(srv, "/api/history")[1])["chats"], [])

    def test_settings_endpoint(self):
        srv = make()
        self.addCleanup(srv.close)
        seen = []
        srv.state.on_settings = seen.append
        r = json.loads(call(srv, "/api/settings")[1])
        self.assertEqual(r["values"]["window.edit_mode"], "ask")
        srv.state.mode = "chat"
        call(srv, "/api/settings", {"changes": {"window.theme": "dark"}})
        self.assertEqual(srv.state.mode, "chat")                 # other settings leave the mode alone
        call(srv, "/api/settings", {"changes": {"window.edit_mode": "auto"}})
        self.assertEqual(srv.state.mode, "auto")
        self.assertEqual(len(seen), 2)
        code, body = call(srv, "/api/settings", {"changes": {"panel_width": 1}})
        self.assertEqual(code, 400)
        self.assertIn("between", json.loads(body)["error"])
        self.assertEqual(call(srv, "/api/settings", token=False)[0], 403)
        self.assertEqual(call(srv, "/api/history", token=False)[0], 403)


if __name__ == "__main__":
    unittest.main()
