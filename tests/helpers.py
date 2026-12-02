"""Shared test setup: import the package from the repo and keep the user's
config and log out of the tests."""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from craftclaude import core, history  # noqa: E402

_tmp = tempfile.mkdtemp(prefix="craft-claude-test-")
core.CONFIG_PATH = os.path.join(_tmp, "config.json")   # doesn't exist: defaults only
core.LOG_PATH = os.path.join(_tmp, "log.txt")
history.HISTORY_DIR = os.path.join(_tmp, "history")


def client(cls, title="", addr="0x1", focus=0, at=(0, 0), size=(1000, 800), floating=False,
           ws=1, monitor=0, pid=100):
    return {"class": cls, "title": title, "address": addr, "focusHistoryID": focus, "at": list(at),
            "size": list(size), "floating": floating, "workspace": {"id": ws, "name": str(ws)},
            "monitor": monitor, "pid": pid}
