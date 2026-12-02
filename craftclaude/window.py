"""The Claude panel: a GTK window around a WebKit view of the chat page, plus the
chat server and the Hyprland docking, all in one single-instance process.

    craft-claude [toggle|show|hide|daemon|quit]

The first launch starts everything; later launches send their command to the
running panel (Gtk.Application handles that) and exit. `daemon` starts it in the
background without opening the panel: only the floating button shows, over the
craft app you're in. Closing the window only hides it, so the conversation is
kept until `craft-claude quit`."""

from __future__ import annotations

import os
import subprocess
import sys

COMMANDS = ("toggle", "show", "hide", "daemon", "quit")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if len(argv) > 1 and argv[1] not in COMMANDS:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import GLib
    GLib.set_prgname("craft-claude")          # Wayland app id = window class
    GLib.set_application_name("Claude")
    from gi.repository import Gdk, GdkPixbuf, Gio, Gtk, WebKit2

    from . import core
    from .chatserver import ChatServer, logo_path, look
    from .dock import BUTTON_TITLE, Docker, register_button_rule, register_rule

    try:
        scheme = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                                capture_output=True, text=True, timeout=2).stdout
        if "dark" in scheme:
            Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
    except Exception:
        pass

    app = Gtk.Application(application_id="io.github.meivenn.craftclaude",
                          flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    st: dict = {"win": None, "server": None, "docker": None, "button": None}
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def build_button(size: int):
        """A small round borderless window; clicking it toggles the panel."""
        btn = Gtk.Window(title=BUTTON_TITLE)
        btn.set_decorated(False)
        btn.set_resizable(False)
        btn.set_default_size(size, size)
        btn.set_skip_taskbar_hint(True)
        btn.set_accept_focus(False)
        visual = btn.get_screen().get_rgba_visual()
        if visual is not None:
            btn.set_visual(visual)
            btn.set_app_paintable(True)
        css = Gtk.CssProvider()
        css.load_from_data(b"window.craft-claude-button { background-color: transparent; }")
        btn.get_style_context().add_class("craft-claude-button")
        btn.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        scale = max(2, btn.get_scale_factor())   # draw sharp on fractional scaling
        pb = GdkPixbuf.Pixbuf.new_from_file_at_size(os.path.join(root, "icons", "button.svg"),
                                                    size * scale, size * scale)
        image = Gtk.Image.new_from_surface(Gdk.cairo_surface_create_from_pixbuf(pb, scale, None))
        box = Gtk.EventBox()
        box.set_visible_window(False)
        box.add(image)
        box.set_tooltip_text("Claude panel")
        box.connect("button-release-event", lambda *a: (clicked(), True)[1])
        btn.add(box)
        # it isn't something to close: ignore close requests (killactive, Alt+F4…)
        btn.connect("delete-event", lambda *a: True)
        return btn

    def set_button(show: bool):   # from the docking thread
        def run():
            btn = st["button"]
            if btn is None:
                return False
            if show:
                register_button_rule(int(core.config()["button_size"]))
                btn.show_all()
            else:
                btn.hide()
            return False
        GLib.idle_add(run)

    def apply_settings(cfg: dict):   # from the settings page (server thread)
        def run():
            want = bool(cfg.get("button", True))
            size = int(cfg["button_size"])
            old = st["button"]
            if old is not None and (not want or st.get("button_size") != size):
                old.destroy()
                st["button"] = None
            if want and st["button"] is None:
                st["button"] = build_button(size)
            st["button_size"] = size
            d = st["docker"]
            d.on_button = set_button if st["button"] is not None else None
            d.button_shown = False          # shown again on the next dock
            if st["button"] is not None:
                register_button_rule(size)
            if st["win"].get_visible():
                register_rule(int(cfg["panel_width"]))
            d._wake.set()
            return False
        GLib.idle_add(run)

    def build():
        server = st["server"] = ChatServer()
        server.state.on_settings = apply_settings
        cfg = core.config()
        if cfg.get("button", True):
            st["button"] = build_button(int(cfg["button_size"]))
        st["button_size"] = int(cfg["button_size"])
        docker = st["docker"] = Docker(os.getpid(), on_anchor=lambda c: setattr(server.state, "anchor", c),
                                       on_button=set_button if st["button"] is not None else None)
        win = Gtk.ApplicationWindow(application=app, title=look(cfg)["name"])
        win.set_default_size(int(cfg["panel_width"]), 800)
        icon = logo_path(cfg.get("window") or {})[0]
        try:
            win.set_icon_from_file(icon)
        except Exception:
            pass
        view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
        s = view.get_settings()
        s.set_enable_developer_extras(False)

        def policy(v, decision, kind):
            # links in answers open in the normal browser
            if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                uri = decision.get_navigation_action().get_request().get_uri()
                if not uri.startswith(server.url.split("?")[0]):
                    decision.ignore()
                    Gtk.show_uri_on_window(win, uri, Gtk.get_current_event_time())
                    return True
            elif kind == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
                uri = decision.get_navigation_action().get_request().get_uri()
                decision.ignore()
                Gtk.show_uri_on_window(win, uri, Gtk.get_current_event_time())
                return True
            return False

        view.connect("decide-policy", policy)
        view.load_uri(server.url)
        win.add(view)
        win.connect("delete-event", lambda *a: (hide(), True)[1])
        st["win"] = win

    def show():
        register_rule(int(core.config()["panel_width"]))
        st["win"].show_all()
        st["win"].present()
        st["docker"].show()

    def hide():
        st["docker"].hide()
        st["win"].hide()

    def toggle():
        if st["win"].get_visible():
            hide()
        else:
            show()

    def clicked():
        if st["win"].get_visible():
            hide()
            st["docker"].focus_app()   # the click focused the button; hand it back
        else:
            show()

    def quit_():
        st["docker"].hide()
        st["server"].close()
        app.quit()

    def on_command_line(app_, cmdline):
        args = cmdline.get_arguments()
        cmd = args[1] if len(args) > 1 else "toggle"
        first = st["win"] is None
        if first:
            build()
            app.hold()   # keep running while the window is hidden
        if cmd == "quit":
            quit_()
        elif cmd == "daemon":
            pass                     # running is all it asks for
        elif cmd == "hide":
            hide()
        elif cmd == "show":
            show()
        else:
            toggle()
        return 0

    app.connect("command-line", on_command_line)
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(main())
