import unittest

import helpers  # noqa: F401
from craftclaude.describe import always_label, describe_tool, describe_visual, status_label


class DescribeTool(unittest.TestCase):
    def test_deckcraft(self):
        t, d = describe_tool("deckcraft", "add_slide", {"layout": "titleAndContent", "title": "Q3", "body": "Up"})
        self.assertEqual(t, "Add a title and content slide")
        self.assertEqual(d, "Q3\nUp")
        t, d = describe_tool("deckcraft", "run_command", {"command": "shape.fill", "params": {"color": "#ff0000"}})
        self.assertEqual(t, "Run “shape.fill”")
        self.assertIn("color: #ff0000", d)
        t, d = describe_tool("deckcraft", "batch", {"commands": [{"command": "slide.new"}, {"command": "format.bold"}]})
        self.assertEqual(t, "Run 2 commands")
        self.assertIn("• slide.new", d)
        self.assertEqual(describe_tool("deckcraft", "set_text", {"id": 7, "text": "Hi"}),
                         ("Replace the text of shape 7", "Hi"))
        self.assertEqual(describe_tool("deckcraft", "save_presentation", {"path": "~/a.pptx"})[0],
                         "Save the presentation as ~/a.pptx")
        t, d = describe_tool("deckcraft", "add_text_box", {"text": "Note", "x": 10, "y": 20, "w": 300, "h": 40})
        self.assertEqual(t, "Add a text box to the current slide")
        self.assertIn("at 10, 20, 300 × 40", d)

    def test_wordcraft(self):
        self.assertEqual(describe_tool("wordcraft", "type_text", {"text": "Hello"}),
                         ("Type at the cursor (replacing the selection)", "Hello"))
        t, d = describe_tool("wordcraft", "type_text", {"paragraphs": ["One", "Two"]})
        self.assertEqual(t, "Type 2 paragraphs at the cursor")
        self.assertEqual(d, "One\nTwo")
        self.assertEqual(describe_tool("wordcraft", "execute", {"command": "format.bold"})[0], "Run “format.bold”")
        self.assertEqual(describe_tool("wordcraft", "key", {"key": "B", "cmd": True})[0], "Press cmd+B")

    def test_gridcraft(self):
        t, d = describe_tool("gridcraft", "write_range", {"range": "A1", "values": [[1, 2], ["x", None]]})
        self.assertEqual(t, "Write cells from A1")
        self.assertEqual(d, "1\t2\nx\t")
        self.assertEqual(describe_tool("gridcraft", "set_cell", {"cell": "B2", "input": "=SUM(A1:A9)"}),
                         ("Enter B2", "=SUM(A1:A9)"))
        t, d = describe_tool("gridcraft", "format_range", {"range": "A1:B2", "bold": True, "fillColor": "#eee"})
        self.assertEqual(t, "Format A1:B2")
        self.assertIn("bold: true", d)
        rows = [[i] for i in range(12)]
        self.assertIn("… 4 more rows", describe_tool("gridcraft", "write_range", {"range": "A1", "values": rows})[1])

    def test_photocraft_lightcraft_pdfcraft(self):
        self.assertEqual(describe_tool("photocraft", "command_run", {"id": "image.autoTone"})[0], "Run “image.autoTone”")
        self.assertEqual(describe_tool("photocraft", "doc_new", {"width": 800, "height": 600})[0],
                         "Create a new image (800 × 600 px)")
        t, d = describe_tool("lightcraft", "set_develop", {"id": 4, "values": {"light.exposure": 0.5}})
        self.assertEqual(t, "Change the develop settings of photo 4")
        self.assertIn("light.exposure: 0.5", d)
        self.assertEqual(describe_tool("lightcraft", "cmd_photo_deletePermanently", {})[0],
                         "Run “photo.deletePermanently” (permanently)")
        self.assertEqual(describe_tool("pdfcraft", "page_delete", {"pages": [2, 3]})[0], "Delete pages 2, 3")
        t, d = describe_tool("pdfcraft", "text_replace", {"find": "foo", "replace": "bar"})
        self.assertEqual(t, "Replace text on every page")
        self.assertEqual(d, "“foo”  →  “bar”")
        self.assertEqual(describe_tool("pdfcraft", "doc_set_info", {"key": "Title", "value": "Q"}),
                         ("Set the document's Title", "Q"))

    def test_unknown_tool_and_bad_args(self):
        t, d = describe_tool("deckcraft", "some_new_tool", {"a": 1})
        self.assertEqual(t, "Use some new tool")
        self.assertIn('"a": 1', d)
        # a describer that trips over odd arguments falls back instead of failing
        self.assertEqual(describe_tool("gridcraft", "insert_chart", None)[0], "Insert a chart from None")
        self.assertEqual(describe_tool("nope", "x", {}), ("Use x", ""))

    def test_labels(self):
        self.assertEqual(always_label("write_range"), "Always allow cell edits")
        self.assertEqual(always_label("execute"), "Always allow commands")
        self.assertEqual(always_label("whatever"), "Always allow this")
        self.assertEqual(status_label("inspect_document", "presentation"), "Looking at the presentation…")
        self.assertEqual(status_label("render_slide"), "Looking at the result…")
        self.assertEqual(status_label("add_slide"), "Adding a slide…")
        self.assertEqual(status_label("frobnicate", "PDF"), "Working on the PDF…")

    def test_visual(self):
        v = describe_visual("add_shape", {"fill": "ff8800", "line": "none"})
        self.assertEqual(v["colors"], [{"css": "#ff8800", "label": "ff8800"}])
        self.assertEqual(describe_visual("add_shape", {}), {})


if __name__ == "__main__":
    unittest.main()
