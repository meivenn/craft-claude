# Claude panel for the ArtCraft apps

A Claude side panel for DeckCraft, WordCraft, GridCraft, PhotoCraft, LightCraft and
PdfCraft on Hyprland. It looks and works like the chat window of
[Claude for LibreOffice](https://github.com/meivenn/libreoffice-claude) and reuses its
code (MIT): the same chat page, the three edit modes (Ask before edits / Edit
automatically / Chat only), permission cards with Allow / Always allow / Deny, and
streamed answers.

> Unofficial community project. Not affiliated with or endorsed by Anthropic or
> the makers of the ArtCraft apps.

The craft apps have no plugin system, so the panel is its own window. A small round
Claude button floats near the top-right corner of the craft window you're in; click
it (or press the key below) to show or hide the panel, docked to the right of that
window. The panel follows you when you switch to another craft app.

## How it works

- **Which app:** the most recently focused window whose class is
  `ai.storyteller.<app>` (from `hyprctl clients`, so it stays right while the panel
  itself has focus).
- **Which tools:** Claude gets only that app's MCP server, through
  `bin/craft-mcp <app>`. That script attaches to the running app when its
  control port is open (live: changes appear in the window) and otherwise starts
  a headless session. PdfCraft is always headless.
- **Which files:** headless DeckCraft, WordCraft, PhotoCraft and PdfCraft can only
  read and write under your home folder. GridCraft and LightCraft have no such limit,
  and neither does an app Claude drives live.
- **Header:** app, document name and where you are (for example "DeckCraft ·
  Presentation1 · Live · Slide 2 of 3"). The panel asks the app's own MCP server:
  `inspect_document` (DeckCraft), `list_documents` (WordCraft),
  `inspect_workbook` (GridCraft), `session_list` (PhotoCraft) and `doc_inspect`
  (LightCraft). For headless apps it uses the window title. The panel never
  touches the apps' control ports or tokens itself.
- **Ask before edits:** read-only tools run without asking. These are the tools the
  server marks `readOnlyHint`, plus a few that only move the view or selection
  (`go_to_slide`, `select`, `select_text`, `doc_select`, `select_photos`). Anything
  else shows a card titled in plain words, such as "Add a title and content slide",
  "Write cells from A1" or "Delete pages 2, 3". "Always allow" lasts for the current
  chat with that app.
- **Conversations:** one per app. Switching apps swaps the thread shown in the
  panel; "New chat" (the pencil) starts that app's conversation over.
- **History:** every chat is saved as you go (one JSON file per chat in
  `~/.local/share/craft-claude/history`, readable only by you, the newest 500
  kept). The clock button lists them by day, for this app or all apps, with a
  search box. Opening one shows it as it was and lets Claude carry on where it
  left off. Turn it off, or delete everything, in Settings.
- **Docking:** the panel is a floating window, 420 px wide by default.
  - Beside a **floating** craft window: it goes to the right of the app. If there
    isn't room, the app is narrowed to make room, and gets its width back when the
    panel hides or moves to another app.
  - Over a **tiled** craft window: it sits along the app's right edge. Tiled layouts
    can't be narrowed reliably, and the panel never changes your layout.
  - It follows focus to other craft apps, on any workspace, through Hyprland's event
    socket, and re-docks when the app moves or resizes.
- **Button:** a borderless 34 px window (same class, title `craft-claude-floating-button`)
  that never takes focus. It sits 12 px in from the app's right edge and 40 px down,
  moves to the panel's left edge while the panel covers that corner, and hides when
  no craft app is open or the app is fullscreen. It ignores close requests
  (killactive, Alt+F4); `craft-claude quit` or `"button": false` removes it.

## Install

Needs Python 3 with PyGObject, GTK 3 and WebKit2GTK 4.1 (`python-gobject`,
`webkit2gtk-4.1`), bash, the `claude` CLI, and the craft apps with their `<app>-cli`
commands. Clone the repo, for example to `~/craft-claude`; `bin/craft-mcp` and
`bin/photocraft-control` run from there.

### Menu entries

Set these up by hand. Copy each app's entry, then change its `Exec` line (use your own
home folder; menu entries don't understand `~`):

```bash
mkdir -p ~/.local/share/applications
cp /usr/share/applications/ai.storyteller.*craft.desktop ~/.local/share/applications/
```

| app | `Exec=/home/YOU/craft-claude/craft-claude launch` followed by |
| --- | --- |
| DeckCraft | `deckcraft --control 7990 %F` |
| WordCraft | `wordcraft --control 7991 %F` |
| GridCraft | `env GRIDCRAFT_CONTROL_PORT=7992 gridcraft %F` |
| PhotoCraft | `/home/YOU/craft-claude/bin/photocraft-control %F` |
| LightCraft | `lightcraft --control 7980 %F` |
| PdfCraft | `pdfcraft %U` |

`launch` starts the panel in the background (button only) and then the app. The other
parts open the control ports; without those Claude works headless. `photocraft-control`
also sets up PhotoCraft's control token (see Known limits).

### Keybinding (Hyprland Lua config)

Add this to your Hyprland Lua config (Ctrl + Alt + Space; the path assumes the
repo is in `~/craft-claude`):

```lua
hl.bind(
    "CTRL + ALT + SPACE",
    hl.dsp.exec_cmd(os.getenv("HOME") .. "/craft-claude/craft-claude toggle"),
    { description = "Claude panel for the craft apps" }
)
```

Optional: the panel adds a runtime window rule every time it opens, so it maps as
floating instead of tiling for a moment first. That rule is lost when the config
reloads and is added back straight away. To make it permanent, add this to
`window_rules.lua`:

```lua
hl.window_rule({
    name  = "craft-claude-panel",
    match = { class = "^(craft-claude)$" },
    float = true,
    size  = "420 800",
})
```

### Commands

```
craft-claude [toggle|show|hide|daemon|quit]
craft-claude launch COMMAND...
```

The first call starts the panel (chat server, window, docking, button). Later calls
go to the running panel. `daemon` starts it without opening the panel, so only the
button shows; `launch` does that and then runs COMMAND (used by the menu entries).
Closing the window only hides it, so conversations are kept until
`craft-claude quit`.

To have the button even for apps started some other way, start the daemon with the
session: add this line inside the `hl.on("hyprland.start", function() ... end)`
block of `autostart.lua` (not added for you):

```lua
hl.exec_cmd("$HOME/craft-claude/craft-claude daemon")
```

## Settings

The sliders button in the panel's header opens the settings page: model, the mode
the panel starts in, time limit, theme, name, greeting, accent colour, panel
width and gap, the narrowest an app may get, the floating button and its size,
and chat history. Changes save as you make them and apply straight away. They go
to `~/.config/craft-claude/config.json`; other keys in that file are kept.

You can also edit the file by hand. Everything is optional:

```json
{
  "model": "claude-sonnet-5-5",
  "panel_width": 420,
  "panel_gap": 6,
  "min_app_width": 640,
  "button": true,
  "button_size": 34,
  "button_offset": [12, 40],
  "history": true,
  "mcp_command": "~/craft-claude/bin/craft-mcp",
  "timeout": 600,
  "max_doc_chars": 60000,
  "window": {
    "name": "Claude",
    "edit_mode": "ask",
    "theme": "auto",
    "greeting": "What are we making?",
    "colors": {"accent": "#c96442"},
    "logo": "~/Pictures/me.png",
    "logo_thinking": "~/Pictures/me-thinking.gif"
  }
}
```

`button: false` turns the floating button off (restart with `craft-claude quit`).
`button_offset` is how far in from the app's right edge and down from its top.
The `window` keys are the same as in Claude for LibreOffice. The log is in
`~/.cache/craft-claude/log.txt`.

## Known limits

- **PhotoCraft live** needs a control token as well as the port. The menu entry starts
  PhotoCraft through `bin/photocraft-control`, which passes
  `--control-token-file $XDG_RUNTIME_DIR/photocraft/control-7993.token`. PhotoCraft
  creates that file, in a folder only you can read. `craft-mcp photocraft` passes the
  same file to the bridge. A PhotoCraft started some other way (no token file) is
  treated as headless, both by `craft-mcp` and by the panel's header.
- Headless sessions work on their own copy of a file. Changes reach the open window
  only after Claude saves and you reopen the file.

## Development

```
python3 -m unittest discover -s tests -t tests      # server, cards, docking plans
python3 -m craftclaude.chatserver                     # server alone; open the printed URL in a browser
python3 tests/live_chat.py pdfcraft "Open ~/x.pdf and read page 1"   # end to end, needs claude
```

`craftclaude/`:

| file | what |
| --- | --- |
| `window.py` | GTK/WebKit window and floating button, single instance, commands |
| `chatserver.py` | local HTTP + SSE server: modes, permission cards, context for Claude |
| `core.py` | config, `claude -p` command line and streaming |
| `apps.py` | the craft apps, focused window, live/headless, header summaries, read-only tools |
| `mcpclient.py` | small stdio MCP client (header and tool list) |
| `settings.py` | the settings page: allowed keys, checks, writing config.json |
| `history.py` | saved chats (one JSON file each) and recording answers |
| `describe.py` | permission card titles, "Always allow" labels, status lines |
| `dock.py` | Hyprland docking: pure plans plus the dispatchers that apply them |
| `approver.py` | `--permission-prompt-tool` MCP server that asks the panel |

## License

MIT, like Claude for LibreOffice, which much of this code comes from.
