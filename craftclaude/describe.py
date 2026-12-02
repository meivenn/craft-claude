"""Plain-language titles for permission cards, "Always allow" labels and the
status line shown while a tool runs, for the craft apps' common tools."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re


def clip(text, n: int = 600) -> str:
    text = str(text if text is not None else "")
    return text if len(text) <= n else text[:n].rstrip() + "…"


def _name(path) -> str:
    return os.path.basename(str(path or "")) or "the document"


def _json(a) -> str:
    return clip(json.dumps(a, ensure_ascii=False, indent=1))


def _params(p) -> str:
    if not p:
        return ""
    if isinstance(p, dict):
        return "\n".join(f"{k}: {clip(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False), 200)}"
                         for k, v in p.items())
    return clip(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False), 400)


def _command(cmd: str) -> str:
    """'slide.new' -> 'slide.new' as code-ish text for titles."""
    return f"“{cmd}”" if cmd else "a command"


def _steps(steps, key_cmd: str, key_params: str) -> str:
    lines = []
    for s in (steps or [])[:10]:
        if isinstance(s, str):
            lines.append(f"• {s}")
        elif isinstance(s, dict):
            cmd = s.get(key_cmd) or s.get("command") or s.get("id") or s.get("name") or "?"
            p = s.get(key_params) or s.get("params") or s.get("arguments")
            lines.append(f"• {cmd}" + (f"  {clip(json.dumps(p, ensure_ascii=False), 160)}" if p else ""))
    if len(steps or []) > 10:
        lines.append(f"… {len(steps) - 10} more")
    return "\n".join(lines)


def _rows(rows, n: int = 8) -> str:
    rows = rows or []
    if not isinstance(rows, list):
        return clip(rows)
    out = "\n".join("\t".join("" if v is None else str(v) for v in (r if isinstance(r, list) else [r]))
                    for r in rows[:n])
    return clip(out + (f"\n… {len(rows) - n} more rows" if len(rows) > n else ""))


def _box(a: dict) -> str:
    if all(a.get(k) is not None for k in ("x", "y")):
        s = f"at {a['x']:g}, {a['y']:g}" if isinstance(a["x"], (int, float)) else f"at {a['x']}, {a['y']}"
        if a.get("w") is not None and a.get("h") is not None:
            s += f", {a['w']} × {a['h']}"
        return s
    return ""


def _lines(*parts) -> str:
    return "\n".join(p for p in parts if p)


def _pages(v) -> str:
    if v in (None, "", "all"):
        return "every page"
    if isinstance(v, (int, str)):
        return f"page {v}" if str(v).isdigit() else f"pages {v}"
    v = list(v)
    return f"page {v[0]}" if len(v) == 1 else "pages " + ", ".join(map(str, v))


# ---- per app: tool -> (title, detail)

def _deckcraft(t: str, a: dict):
    if t == "run_command":
        return f"Run {_command(a.get('command'))}", _params(a.get("params"))
    if t == "batch":
        n = len(a.get("commands") or [])
        return f"Run {n} command{'s' if n != 1 else ''}", _steps(a.get("commands"), "command", "params")
    if t == "add_slide":
        layout = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(a.get("layout") or "")).lower()
        return (f"Add a {layout} slide" if layout else "Add a slide",
                _lines(clip(a.get("title"), 200), clip(a.get("body"), 400)))
    if t == "add_text_box":
        return "Add a text box to the current slide", _lines(clip(a.get("text"), 400), _box(a))
    if t == "add_shape":
        return (f"Add a {a.get('preset') or 'shape'} to the current slide",
                _lines(clip(a.get("text"), 300), _box(a), a.get("fill") and f"fill: {a['fill']}"))
    if t == "set_text":
        return f"Replace the text of shape {a.get('id')}", clip(a.get("text"))
    if t == "insert_picture":
        return "Insert a picture", _lines(a.get("path") or (a.get("name") and f"{a['name']} (data)"), _box(a))
    if t == "insert_table":
        return f"Insert a {a.get('rows')} × {a.get('cols')} table", _rows(a.get("data"))
    if t == "insert_chart":
        series = a.get("series") or []
        return (f"Insert a {a.get('type') or ''} chart".replace("  ", " "),
                _lines(clip(a.get("title"), 200),
                       a.get("categories") and "categories: " + clip(", ".join(map(str, a["categories"])), 200),
                       f"{len(series)} series" if series else ""))
    if t == "new_presentation":
        return "Start a new presentation" + (f" ({a['theme']} theme)" if a.get("theme") else ""), ""
    if t == "open_presentation":
        return f"Open {a.get('path')}", ""
    if t == "save_presentation":
        return "Save the presentation" + (f" as {a['path']}" if a.get("path") else ""), ""
    if t == "export":
        return (f"Export {a.get('format') or ''} to {a.get('path')}".replace("  ", " "),
                _lines("all slides" if a.get("all") else a.get("slide") and f"slide {a['slide']}"))
    if t == "type_text":
        return "Type text into the slide", clip(a.get("text"))
    if t == "key":
        return f"Press {'+'.join([*(a.get('mods') or []), str(a.get('key'))])}", ""
    if t == "pointer":
        return "Use the mouse on the slide", _json(a.get("events"))
    if t == "select_tool":
        return f"Pick the {a.get('tool')} tool", a.get("preset") or ""
    if t == "call_app":
        return f"Call the app's {a.get('method')}", _params(a.get("params"))
    return None


def _wordcraft(t: str, a: dict):
    if t == "execute":
        return f"Run {_command(a.get('command'))}", _params(a.get("params"))
    if t == "batch":
        n = len(a.get("commands") or [])
        return f"Run {n} command{'s' if n != 1 else ''}", _steps(a.get("commands"), "command", "params")
    if t == "type_text":
        if a.get("paragraphs"):
            ps = a["paragraphs"]
            return (f"Type {len(ps)} paragraph{'s' if len(ps) != 1 else ''} at the cursor",
                    clip("\n".join(p if isinstance(p, str) else str(p.get("text", p)) for p in ps)))
        return "Type at the cursor (replacing the selection)", clip(a.get("text"))
    if t == "insert_table":
        return "Insert a table at the cursor", _rows(a.get("values"))
    if t == "new_document":
        return "Start a new " + (f"{a['template']} " if a.get("template") else "") + "document", ""
    if t == "open_document":
        return f"Open {a.get('path')}", ""
    if t == "save_document":
        return "Save the document" + (f" as {a['path']}" if a.get("path") else ""), ""
    if t == "click":
        return f"Click in the window at {a.get('x')}, {a.get('y')}", ""
    if t == "key":
        mods = [m for m in ("cmd", "alt", "shift") if a.get(m)]
        return f"Press {'+'.join([*mods, str(a.get('key'))])}", ""
    return None


def _gridcraft(t: str, a: dict):
    sheet = lambda r: str(r or "")  # noqa: E731
    if t == "execute_command":
        return f"Run {_command(a.get('command'))}", _params(a.get("params"))
    if t == "write_range":
        return f"Write cells from {sheet(a.get('range'))}", _rows(a.get("values"))
    if t == "set_cell":
        return f"Enter {a.get('cell')}", clip(a.get("input"), 300)
    if t == "format_range":
        keys = ("bold", "italic", "underline", "fontName", "fontSize", "fontColor", "fillColor",
                "numberFormat", "horizontalAlign", "wrapText", "borders")
        return (f"Format {sheet(a.get('range'))}",
                "\n".join(f"{k}: {clip(json.dumps(a[k]) if not isinstance(a[k], str) else a[k], 120)}"
                          for k in keys if a.get(k) is not None))
    if t == "insert_chart":
        return (f"Insert a {a.get('type') or ''} chart from {a.get('range')}".replace("  ", " "),
                _lines(clip(a.get("title"), 200), a.get("at") and f"at {a['at']}"))
    if t == "create_table":
        return f"Make {a.get('range')} a table", _lines(a.get("name"), a.get("style"))
    if t == "sort_range":
        keys = a.get("keys") or []
        return f"Sort {a.get('range') or 'the current region'}", clip(json.dumps(keys), 300)
    if t == "filter":
        if a.get("clear"):
            return "Clear the filter", ""
        return f"Filter by column {a.get('column')}", _params({k: a[k] for k in ("values", "custom", "top", "blanks")
                                                              if a.get(k) is not None})
    if t == "open_workbook":
        return f"Open {a.get('path')}", ""
    if t == "save_workbook":
        return "Save the workbook" + (f" as {a['path']}" if a.get("path") else ""), ""
    if t == "new_workbook":
        return "Create a new workbook" + (f" from the {a['sample']} sample" if a.get("sample") else ""), ""
    if t == "undo":
        return f"Undo {a.get('steps') or 1} change(s)", ""
    if t == "redo":
        return f"Redo {a.get('steps') or 1} change(s)", ""
    return None


def _photocraft(t: str, a: dict):
    if t == "command_run":
        return f"Run {_command(a.get('id'))}", _params(a.get("params"))
    if t == "command_batch":
        n = len(a.get("steps") or [])
        return f"Run {n} command{'s' if n != 1 else ''}", _steps(a.get("steps"), "id", "params")
    if t == "doc_new":
        size = f"{a.get('width') or 1920} × {a.get('height') or 1080} px"
        return f"Create a new image ({size})", _lines(a.get("name"), a.get("background") and f"background: {a['background']}")
    if t == "doc_open":
        return f"Open {a.get('path')}", ""
    if t in ("doc_save", "doc_export"):
        verb = "Save" if t == "doc_save" else "Export"
        return f"{verb} the image" + (f" as {a['path']}" if a.get("path") else ""), a.get("format") or ""
    if t == "doc_close":
        return "Close the image without saving", ""
    if t == "doc_place":
        return f"Place {a.get('path')} as a layer", ""
    if t == "doc_export_layers":
        return f"Export the layers to {a.get('dir')}", a.get("format") or ""
    if t == "ui_set":
        return "Change the app's tool or panels", _params(a.get("fields"))
    if t == "ui_menu_invoke":
        return f"Choose the menu item {_command(a.get('id'))}", ""
    if t == "ui_pointer":
        return "Use the mouse on the image", _json(a.get("events"))
    if t == "control_call":
        return f"Call the app's {a.get('method')}", _params(a.get("params"))
    if t == "jobs_cancel":
        return "Cancel " + (f"job {a['job']}" if a.get("job") else "every running job"), ""
    return None


def _lightcraft(t: str, a: dict):
    photo = f" of photo {a['id']}" if a.get("id") is not None else ""
    if t == "set_develop":
        return f"Change the develop settings{photo}", _params(a.get("values"))
    if t == "crop":
        return f"Crop{photo}", _params({k: v for k, v in a.items() if k != "id"})
    if t == "apply_preset":
        return f"Apply the preset {_command(a.get('preset') or a.get('name'))}{photo}", ""
    if t == "export":
        return f"Export{photo or ' the selected photos'}", _params({k: v for k, v in a.items() if k != "id"})
    if t == "import":
        return "Import photos", _params(a)
    if t in ("run_command", "command_run"):
        return f"Run {_command(a.get('id') or a.get('command'))}", _params(a.get("params"))
    if t == "command_batch":
        n = len(a.get("steps") or [])
        return f"Run {n} command{'s' if n != 1 else ''}", _steps(a.get("steps"), "id", "params")
    if t.startswith("cmd_"):
        cmd = t[4:].replace("_", ".")
        danger = " (permanently)" if cmd.endswith("deletePermanently") else ""
        return f"Run {_command(cmd)}{danger}", _params(a)
    return None


def _pdfcraft(t: str, a: dict):
    if t == "doc_open":
        return f"Open {a.get('path')}", ""
    if t == "doc_save":
        return "Save the PDF" + (f" as {a['path']}" if a.get("path") else " (to its own file)"), ""
    if t == "doc_close":
        return "Close the PDF" + (" and discard changes" if a.get("discard_changes") else ""), ""
    if t == "text_replace":
        return (f"Replace text on {_pages(a.get('pages'))}",
                f"“{clip(a.get('find'), 200)}”  →  “{clip(a.get('replace'), 200)}”")
    if t == "text_edit":
        return "Edit text on the page", _params(a)
    if t == "page_add_text":
        return f"Add text to page {a.get('page')}", clip(a.get("text"))
    if t == "page_delete":
        return f"Delete {_pages(a.get('pages'))}", ""
    if t == "page_rotate":
        return f"Rotate {_pages(a.get('pages'))} by {a.get('degrees') or 90}°", ""
    if t == "page_move":
        return f"Move {_pages(a.get('pages'))} to position {a.get('to')}", ""
    if t == "page_insert_blank":
        return f"Insert a blank page at {a.get('at')}", ""
    if t == "page_insert_file":
        return f"Insert pages of {_name(a.get('path'))} at {a.get('at')}", ""
    if t == "page_extract":
        return f"Copy {_pages(a.get('pages'))} into a new PDF" + (" and delete them" if a.get("delete") else ""), \
            a.get("out") or a.get("out_dir") or ""
    if t == "doc_set_info":
        return f"Set the document's {a.get('key')}", clip(a.get("value"), 300)
    if t == "doc_combine":
        return f"Combine {len(a.get('paths') or [])} files into {a.get('out')}", \
            "\n".join(map(str, (a.get("paths") or [])[:10]))
    if t == "doc_split":
        return f"Split the PDF into {a.get('out_dir')}", ""
    if t == "doc_watermark":
        return "Add a watermark", clip(a.get("text"), 200)
    if t == "form_fill":
        return "Fill in form fields", _params(a.get("values"))
    if t == "comment_add":
        return f"Add a comment on page {a.get('page')}", clip(a.get("text") or a.get("contents"))
    if t == "bookmark_add":
        return f"Add the bookmark “{clip(a.get('title'), 100)}”", f"page {a.get('page')}" if a.get("page") else ""
    if t == "redact_mark":
        return "Mark text for redaction", _params(a)
    if t == "redact_apply":
        return "Apply redactions (removes the content for good)", ""
    if t == "edit_undo":
        return "Undo the last change", ""
    if t == "edit_redo":
        return "Redo", ""
    if t == "command_run":
        return f"Run {_command(a.get('id'))}", _params(a.get("params"))
    if t == "command_batch":
        n = len(a.get("steps") or [])
        return f"Run {n} command{'s' if n != 1 else ''}", _steps(a.get("steps"), "id", "params")
    return None


DESCRIBERS = {"deckcraft": _deckcraft, "wordcraft": _wordcraft, "gridcraft": _gridcraft,
              "photocraft": _photocraft, "lightcraft": _lightcraft, "pdfcraft": _pdfcraft}


def describe_tool(app: str, tool: str, args: dict) -> tuple[str, str]:
    """A plain-language title and preview for a permission card."""
    args = args if isinstance(args, dict) else {}
    fn = DESCRIBERS.get(app)
    try:
        out = fn(tool, args) if fn else None
    except Exception:
        out = None
    if out:
        return out[0], out[1] or ""
    return f"Use {tool.replace('_', ' ')}", _json(args) if args else ""


# ---- "Always allow" labels

_ALWAYS_GROUPS = {
    "Always allow commands": {"run_command", "execute", "execute_command", "command_run", "batch",
                              "command_batch"},
    "Always allow typing": {"type_text"},
    "Always allow adding slides": {"add_slide"},
    "Always allow adding shapes": {"add_shape", "add_text_box"},
    "Always allow text changes": {"set_text", "text_replace", "text_edit", "page_add_text"},
    "Always allow inserting": {"insert_picture", "insert_table", "insert_chart", "doc_place"},
    "Always allow cell edits": {"write_range", "set_cell"},
    "Always allow formatting": {"format_range"},
    "Always allow saving": {"save_presentation", "save_document", "save_workbook", "doc_save"},
    "Always allow develop changes": {"set_develop", "crop", "apply_preset"},
    "Always allow page changes": {"page_rotate", "page_move", "page_insert_blank"},
    "Always allow opening files": {"open_presentation", "open_document", "open_workbook", "doc_open"},
}


def always_label(tool: str) -> str:
    for label, tools in _ALWAYS_GROUPS.items():
        if tool in tools:
            return label
    return "Always allow this"


# ---- status line while a tool runs

_STATUS = [
    (r"^(inspect|list|command_list|get|read|query|doc_info|doc_list|doc_inspect|session_list|text_(extract|find|word_count|styles|lines|paragraphs|fonts)|form_fields|bookmark_list|comment_list|object_list|ui_inspect|evaluate_formula|parity|jobs_list)",
     "Looking at the {noun}…"),
    (r"^(render|screenshot|ui_screenshot|page_render|doc_render_preview)", "Looking at the result…"),
    (r"^(add_slide)", "Adding a slide…"),
    (r"^(add_shape|add_text_box|insert_)", "Adding to the {noun}…"),
    (r"^(write_range|set_cell)", "Writing cells…"),
    (r"^(format_range)", "Formatting cells…"),
    (r"^(save|doc_save|doc_export|export)", "Saving…"),
    (r"^(open|doc_open)", "Opening a file…"),
    (r"^(go_to_slide|select|doc_select)", "Moving around…"),
    (r"^(set_develop|crop|apply_preset|cmd_develop)", "Developing the photo…"),
    (r"^(page_)", "Changing pages…"),
]


def status_label(tool: str, noun: str = "document") -> str:
    for pat, label in _STATUS:
        if re.match(pat, tool):
            return label.format(noun=noun)
    return f"Working on the {noun}…"


# ---- pictures for permission cards

IMAGE_MAX = 3 * 1024 * 1024
_COLOR_KEYS = ("fill", "color", "fillColor", "fontColor", "background", "line")


def describe_visual(tool: str, a: dict) -> dict:
    """Colour swatches and a picture thumbnail for a permission card."""
    out: dict = {}
    colors = []
    for k in _COLOR_KEYS:
        v = a.get(k) if isinstance(a, dict) else None
        if isinstance(v, str) and v.strip() and v.strip().lower() != "none":
            css = v.strip()
            if re.fullmatch(r"[0-9a-fA-F]{6}|[0-9a-fA-F]{3}", css):
                css = "#" + css
            elif not css.startswith(("#", "rgb")):
                css = re.sub(r"[\s_-]", "", css.lower())
            colors.append({"css": css, "label": v.strip()})
    if colors:
        out["colors"] = colors
    img = a.get("path") if isinstance(a, dict) and tool in ("insert_picture", "doc_place", "page_add_image") else None
    if isinstance(img, str) and img:
        p = os.path.expanduser(img)
        mime = mimetypes.guess_type(p)[0] or ""
        try:
            if mime.startswith("image/") and mime != "image/svg+xml" and os.path.getsize(p) <= IMAGE_MAX:
                with open(p, "rb") as f:
                    out["image"] = f"data:{mime};base64," + base64.b64encode(f.read()).decode()
        except OSError:
            pass
    return out
