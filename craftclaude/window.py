"""The Claude panel: a GTK window around a WebKit view of the chat page, plus the
chat server and the Hyprland docking, all in one single-instance process.

    craft-claude [toggle|show|hide|quit]

The first launch starts everything; later launches send their command to the
running panel (Gtk.Application handles that) and exit. Closing the window only
hides it, so the conversation is kept until `craft-claude quit`."""

from __future__ import annotations

import os
import subprocess
import sys

COMMANDS = ("toggle", "show", "hide", "quit")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if len(argv) > 1 and argv[1] not in COMMANDS:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import GLib
    GLib.set_prgname("craft-claude")          # Wayland app id = window class
    GLib.set_application_name("Claude")
    from gi.repository import Gio, Gtk, WebKit2

    from . import core
    from .chatserver import ChatServer, logo_path, look
    from .dock import Docker, register_rule

    try:
        scheme = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                                capture_output=True, text=True, timeout=2).stdout
        if "dark" in scheme:
            Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
    except Exception:
        pass

    app = Gtk.Application(application_id="io.github.meivenn.craftclaude",
                          flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    st: dict = {"win": None, "server": None, "docker": None}

    def build():
        server = st["server"] = ChatServer()
        docker = st["docker"] = Docker(os.getpid(), on_anchor=lambda c: setattr(server.state, "anchor", c))
        cfg = core.config()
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
        elif cmd == "hide":
            hide()
        elif cmd == "show" or first or not st["win"].get_visible():
            show()
        else:
            hide()
        return 0

    app.connect("command-line", on_command_line)
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(main())
