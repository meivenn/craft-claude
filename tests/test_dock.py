import unittest

import helpers
from craftclaude.dock import Plan, Rect, dock_steps, lua_str, plan, usable_area

AREA = Rect(0, 44, 1536, 820)


class PlanTest(unittest.TestCase):
    def test_usable_area(self):
        mon = {"x": -1550, "y": -860, "width": 1920, "height": 1080, "scale": 1.25, "reserved": [0, 44, 0, 0]}
        self.assertEqual(usable_area(mon), Rect(-1550, -816, 1536, 820))
        rot = {"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1, "transform": 1}
        self.assertEqual(usable_area(rot), Rect(0, 0, 1080, 1920))

    def test_tiled_app_gets_an_overlay_on_its_right_edge(self):
        p = plan(Rect(8, 52, 1520, 804), False, AREA, 420)
        self.assertEqual(p, Plan(Rect(1108, 52, 420, 804)))

    def test_floating_app_with_room(self):
        p = plan(Rect(50, 80, 900, 700), True, AREA, 420, gap=6)
        self.assertEqual(p, Plan(Rect(956, 80, 420, 700)))

    def test_floating_app_is_narrowed(self):
        p = plan(Rect(50, 80, 1400, 700), True, AREA, 420, gap=6)
        self.assertEqual(p.app, Rect(50, 80, 1060, 700))
        self.assertEqual(p.panel, Rect(1116, 80, 420, 700))
        # and once narrowed the plan is steady (no further narrowing)
        self.assertEqual(plan(p.app, True, AREA, 420, gap=6), Plan(p.panel))

    def test_never_narrower_than_min(self):
        p = plan(Rect(900, 80, 700, 700), True, AREA, 420, gap=6, min_app=640)
        self.assertIsNone(p.app)
        self.assertEqual(p.panel, Rect(1180, 80, 420, 700))   # over its right edge

    def test_width_is_capped_on_small_screens(self):
        p = plan(Rect(0, 0, 700, 600), False, Rect(0, 0, 700, 600), 420)
        self.assertEqual(p.panel.w, 350)


class StepsTest(unittest.TestCase):
    def setUp(self):
        self.app = helpers.client("ai.storyteller.deckcraft", addr="0xa", at=(50, 80), size=(1400, 700),
                                  floating=True, ws=9)
        self.panel = helpers.client("craft-claude", addr="0xp", at=(0, 0), size=(420, 800), floating=False, ws=1)

    def test_full_dock(self):
        p = plan(Rect(50, 80, 1400, 700), True, AREA, 420)
        steps = dock_steps(self.panel, self.app, p)
        self.assertEqual(steps, [
            'hl.dsp.window.resize({ x = 1060, y = 700, window = "address:0xa" })',
            'hl.dsp.window.move({ x = 50, y = 80, window = "address:0xa" })',
            'hl.dsp.window.float({ action = "enable", window = "address:0xp" })',
            'hl.dsp.window.move({ workspace = "9", follow = false, window = "address:0xp" })',
            'hl.dsp.window.resize({ x = 420, y = 700, window = "address:0xp" })',
            'hl.dsp.window.move({ x = 1116, y = 80, window = "address:0xp" })',
        ])

    def test_nothing_to_do_when_in_place(self):
        app = dict(self.app, size=[1060, 700])
        panel = dict(self.panel, at=[1116, 80], size=[420, 700], floating=True, workspace={"id": 9, "name": "9"})
        self.assertEqual(dock_steps(panel, app, plan(Rect(50, 80, 1060, 700), True, AREA, 420)), [])

    def test_special_workspace_by_name(self):
        app = dict(self.app, workspace={"id": -98, "name": "special:magic"})
        steps = dock_steps(self.panel, app, Plan(Rect(1, 2, 3, 4)))
        self.assertIn('hl.dsp.window.move({ workspace = "special:magic", follow = false, window = "address:0xp" })',
                      steps)

    def test_lua_strings_are_quoted(self):
        self.assertEqual(lua_str('a"b'), '"a\\"b"')


if __name__ == "__main__":
    unittest.main()


class ButtonTest(unittest.TestCase):
    def test_rect_near_top_right(self):
        from craftclaude.dock import button_rect
        app = Rect(100, 50, 1000, 800)
        self.assertEqual(button_rect(app, None, 34), Rect(1054, 90, 34, 34))
        # panel over the app's right edge: button moves to the panel's left edge
        self.assertEqual(button_rect(app, Rect(680, 50, 420, 800), 34), Rect(634, 90, 34, 34))
        # panel beside the app: button stays on the app
        self.assertEqual(button_rect(app, Rect(1106, 50, 420, 800), 34, (10, 20)), Rect(1056, 70, 34, 34))

    def test_steps(self):
        from craftclaude.dock import button_steps
        target = helpers.client("ai.storyteller.deckcraft", ws=3)
        r = Rect(954, 40, 34, 34)
        btn = helpers.client("craft-claude", title="craft-claude-floating-button", addr="0xb", ws=3,
                             floating=True, at=(954, 40), size=(34, 34))
        self.assertEqual(button_steps(btn, target, r), [])
        raised = button_steps(btn, target, r, raise_it=True)
        self.assertEqual(len(raised), 1)
        self.assertIn("alter_zorder", raised[0])
        away = dict(btn, floating=False, workspace={"id": 1, "name": "1"})
        steps = button_steps(away, target, r)
        self.assertIn("float", steps[0])
        self.assertIn('workspace = "3"', steps[1])
        self.assertIn("x = 954, y = 40", steps[3])          # move after resize
        self.assertIn("alter_zorder", steps[-1])

    def test_panel_and_button_are_told_apart(self):
        from craftclaude.dock import Docker
        d = Docker(100, on_anchor=lambda c: None)
        cs = [helpers.client("craft-claude", title="craft-claude-floating-button", addr="0xb"),
              helpers.client("craft-claude", title="Claude", addr="0xp"),
              helpers.client("craft-claude", title="Claude", addr="0xo", pid=999)]
        self.assertEqual(d.panel_client(cs)["address"], "0xp")
        self.assertEqual(d.button_client(cs)["address"], "0xb")
