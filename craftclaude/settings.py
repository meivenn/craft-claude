"""The settings page: which config keys it may change, how they're checked, and
writing them to ~/.config/craft-claude/config.json.

Only the keys listed here can be set from the page. Everything else in the
file (logo paths, colours for the dark theme, fonts…) is kept as it is."""

from __future__ import annotations

import json
import os
import re
import threading

from . import core

MODELS = ["", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]

# key (dots go into "window": {...}), kind, default, extra
FIELDS: list[tuple[str, str, object, dict]] = [
    ("model", "model", "", {}),
    ("window.edit_mode", "choice", "ask", {"choices": ["ask", "auto", "chat"]}),
    ("window.theme", "choice", "auto", {"choices": ["auto", "light", "dark"]}),
    ("window.name", "text", "Claude", {"max": 40}),
    ("window.greeting", "text", "", {"max": 120}),
    ("window.colors.accent", "color", "", {}),
    ("panel_width", "int", 420, {"min": 300, "max": 900}),
    ("panel_gap", "int", 6, {"min": 0, "max": 60}),
    ("min_app_width", "int", 640, {"min": 300, "max": 2000}),
    ("button", "bool", True, {}),
    ("button_size", "int", 34, {"min": 20, "max": 80}),
    ("timeout", "int", 600, {"min": 30, "max": 3600}),
    ("history", "bool", True, {}),
]
KEYS = {f[0]: f for f in FIELDS}
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MODEL = re.compile(r"^[A-Za-z0-9._:\-\[\]]{1,80}$")
_lock = threading.Lock()


def _get(d: dict, key: str):
    for part in key.split("."):
        if not isinstance(d, dict) or part not in d:
            return None
        d = d[part]
    return d


def _set(d: dict, key: str, value) -> None:
    parts = key.split(".")
    for part in parts[:-1]:
        if not isinstance(d.get(part), dict):
            d[part] = {}
        d = d[part]
    d[parts[-1]] = value


def _drop(d: dict, key: str) -> None:
    parts = key.split(".")
    stack = [d]
    for part in parts[:-1]:
        d = d.get(part)
        if not isinstance(d, dict):
            return
        stack.append(d)
    d.pop(parts[-1], None)
    for parent, part in zip(reversed(stack[:-1]), reversed(parts[:-1])):   # remove emptied dicts
        if parent.get(part) == {}:
            parent.pop(part)


def current(cfg: dict | None = None) -> dict:
    """What the page shows: every field with its effective value."""
    cfg = cfg or core.config()
    out = {}
    for key, kind, default, _ in FIELDS:
        v = _get(cfg, key)
        out[key] = default if v is None else v
    return out


def check(key: str, value):
    """The cleaned value, or ValueError with a message for the page."""
    if key not in KEYS:
        raise ValueError(f"unknown setting {key}")
    _, kind, default, extra = KEYS[key]
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be on or off")
        return value
    if kind == "int":
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a whole number") from None
        if not extra["min"] <= v <= extra["max"]:
            raise ValueError(f"{key} must be between {extra['min']} and {extra['max']}")
        return v
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    value = value.strip()
    if kind == "choice":
        if value not in extra["choices"]:
            raise ValueError(f"{key} must be one of {', '.join(extra['choices'])}")
        return value
    if kind == "color":
        if value and not COLOR.match(value):
            raise ValueError("colours look like #c96442")
        return value
    if kind == "model":
        if value and not MODEL.match(value):
            raise ValueError("that doesn't look like a model name")
        return value
    if len(value) > extra.get("max", 200):
        raise ValueError(f"{key} is too long")
    return value


def _read_file() -> dict:
    try:
        with open(core.CONFIG_PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def _write_file(data: dict) -> None:
    os.makedirs(os.path.dirname(core.CONFIG_PATH), exist_ok=True)
    tmp = core.CONFIG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, core.CONFIG_PATH)


def save(changes: dict) -> dict:
    """Check and write `changes` ({key: value}); a value equal to the default, or
    empty text, removes the key so the default applies. Returns current()."""
    clean = {k: check(k, v) for k, v in changes.items()}     # all or nothing
    with _lock:
        try:
            data = _read_file()
        except ValueError as e:
            raise ValueError(f"{core.CONFIG_PATH} isn't valid JSON, fix or remove it first ({e})") from None
        for key, value in clean.items():
            default = KEYS[key][2]
            if value == default or value == "":
                _drop(data, key)
            else:
                _set(data, key, value)
            if key == "window.colors.accent":        # one accent for both themes
                if value:
                    _set(data, "window.colors_dark.accent", value)
                else:
                    _drop(data, "window.colors_dark.accent")
        _write_file(data)
    return current()


def reset() -> dict:
    """Back to the defaults for everything on the page (other keys stay)."""
    with _lock:
        data = _read_file()
        for key in KEYS:
            _drop(data, key)
        _drop(data, "window.colors_dark.accent")
        _write_file(data)
    return current()
