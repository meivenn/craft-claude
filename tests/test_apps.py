import os
import unittest
from unittest import mock

import helpers
from craftclaude import apps


class Apps(unittest.TestCase):
    def test_classes(self):
        self.assertEqual(apps.app_for_class("ai.storyteller.deckcraft").name, "DeckCraft")
        self.assertIsNone(apps.app_for_class("kitty"))
        self.assertIsNone(apps.app_for_class("ai.storyteller.nope"))

    def test_focused_craft_skips_other_windows(self):
        cs = [helpers.client("kitty", focus=0), helpers.client("craft-claude", focus=1),
              helpers.client("ai.storyteller.gridcraft", addr="0xg", focus=3),
              helpers.client("ai.storyteller.deckcraft", addr="0xd", focus=2)]
        self.assertEqual(apps.focused_craft(cs)["address"], "0xd")
        self.assertIsNone(apps.focused_craft([helpers.client("kitty")]))

    def test_title_doc(self):
        w = apps.APPS["wordcraft"]
        self.assertEqual(apps.title_doc("Report.docx - WordCraft", w), "Report.docx")
        self.assertEqual(apps.title_doc("WordCraft", w), "")
        self.assertEqual(apps.title_doc("Book1", apps.APPS["gridcraft"]), "Book1")
        self.assertEqual(apps.title_doc("LightCraft — LightCraft Library", apps.APPS["lightcraft"]), "LightCraft Library")

    def test_summaries(self):
        d = apps.summarize("deckcraft", {"title": "Deck", "path": None, "dirty": True,
                                         "slides": [{}, {}, {}], "selection": {"slide": 1, "shapes": [5]}})
        self.assertEqual((d["title"], d["line"]), ("Deck", "Slide 2 of 3 · 1 selected"))
        self.assertEqual(apps.summarize("deckcraft", {"slides": [{}], "selection": {}})["line"], "1 slide")
        d = apps.summarize("wordcraft", {"documents": [{"id": 1, "title": "A"}, {"id": 2, "title": "B", "active": True}]})
        self.assertEqual((d["title"], d["line"]), ("B", "2 documents open"))
        d = apps.summarize("gridcraft", {"path": "/x/Budget.xlsx", "activeSheet": 1, "selection": "B2:C4",
                                         "sheets": [{"name": "S1"}, {"name": "Totals"}]})
        self.assertEqual((d["title"], d["line"]), ("Budget.xlsx", "Totals · B2:C4"))
        d = apps.summarize("photocraft", {"active": 0, "documents": [{"index": 0, "name": "Cat", "width": 10, "height": 20}]})
        self.assertEqual((d["title"], d["line"]), ("Cat", "10 × 20 px"))
        self.assertEqual(apps.summarize("photocraft", {"active": None, "documents": []})["line"], "No image open")
        bridge = {"tool": "Brush", "panels": {}, "document": {"layers": []},
                  "session": {"active": 0, "documents": [{"index": 0, "name": "Cat", "width": 10, "height": 20}]}}
        d = apps.summarize("photocraft", bridge)
        self.assertEqual((d["title"], d["line"]), ("Cat", "10 × 20 px"))
        self.assertEqual(set(d["raw"]), {"session", "document"})
        d = apps.summarize("lightcraft", {"library": {"sourceLabel": "All Photos", "selection": {"ids": [1, 2]}},
                                          "stats": {"photos": 40}})
        self.assertEqual(d["line"], "All Photos · 40 photos · 2 selected")
        self.assertEqual(apps.summarize("deckcraft", "not json")["title"], "")


class Live(unittest.TestCase):
    def test_photocraft_needs_its_token_file(self):
        with mock.patch.object(apps, "port_open", lambda port: True), \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/nonexistent"}):
            self.assertTrue(apps.is_live(apps.APPS["deckcraft"]))
            self.assertFalse(apps.is_live(apps.APPS["photocraft"]))
            self.assertEqual(apps.photocraft_token(), "/nonexistent/photocraft/control-7993.token")
            with mock.patch.object(apps.os.path, "isfile", lambda p: p.endswith("control-7993.token")):
                self.assertTrue(apps.is_live(apps.APPS["photocraft"]))
        with mock.patch.object(apps, "port_open", lambda port: False):
            self.assertFalse(apps.is_live(apps.APPS["deckcraft"]))
            self.assertFalse(apps.is_live(apps.APPS["pdfcraft"]))


class FakeClient:
    def __init__(self, tools=None, result=None):
        self._tools = tools or []
        self.result = result
        self.alive = True
        self.calls = []

    def tools(self):
        return self._tools

    def call(self, name, args=None, timeout=None):
        self.calls.append(name)
        return self.result

    def close(self):
        self.alive = False


class InspectorTest(unittest.TestCase):
    def make(self, client, live=True):
        ins = apps.Inspector()
        p1 = mock.patch.object(apps, "McpClient", lambda cmd: client)
        p2 = mock.patch.object(apps, "is_live", lambda app: live)
        p3 = mock.patch.object(apps.core, "mcp_command", lambda cfg, app: ["craft-mcp", app])
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)
        return ins

    def test_read_only_from_annotations_plus_navigation(self):
        tools = [{"name": "inspect_document", "annotations": {"readOnlyHint": True}},
                 {"name": "add_slide", "annotations": {"readOnlyHint": False}},
                 {"name": "go_to_slide", "annotations": {"readOnlyHint": False}},
                 {"name": "run_command"}]
        ins = self.make(FakeClient(tools))
        self.assertEqual(ins.read_only_tools(apps.APPS["deckcraft"]), ["go_to_slide", "inspect_document"])

    def test_read_only_fallback(self):
        ins = self.make(FakeClient([]))
        ro = ins.read_only_tools(apps.APPS["gridcraft"])
        self.assertIn("read_range", ro)
        self.assertIn("select", ro)
        self.assertNotIn("write_range", ro)

    def test_inspect_live_and_headless(self):
        fc = FakeClient(result={"title": "Deck", "slides": [{}], "selection": {"slide": 0}})
        ins = self.make(fc)
        info = ins.inspect(apps.APPS["deckcraft"])
        self.assertTrue(info["live"])
        self.assertEqual((info["title"], info["line"]), ("Deck", "Slide 1 of 1"))
        ins.inspect(apps.APPS["deckcraft"])                 # cached
        self.assertEqual(fc.calls, ["inspect_document"])
        class NotNow(FakeClient):
            def call(self, name, args=None, timeout=None):
                raise RuntimeError("command `document.inspect` is not available right now: no presentation open")
        ins3 = self.make(NotNow())
        info = ins3.inspect(apps.APPS["deckcraft"])
        self.assertEqual((info.get("line"), info.get("error")), ("No presentation open", None))
        ins2 = self.make(FakeClient(result={}), live=False)
        self.assertEqual(ins2.inspect(apps.APPS["deckcraft"]), {"live": False})
        self.assertEqual(ins2.inspect(apps.APPS["pdfcraft"]), {"live": False})


if __name__ == "__main__":
    unittest.main()
