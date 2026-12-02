"""bin/craft-mcp: the arguments each app's CLI is started with (no real apps needed)."""

import os
import socket
import subprocess
import tempfile
import unittest

from craftclaude import core

APPS = ("deckcraft", "wordcraft", "gridcraft", "photocraft", "lightcraft", "pdfcraft")


class CraftMcp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "my home")  # a space must survive
        os.mkdir(self.home)
        for app in APPS:
            stub = os.path.join(tmp.name, f"{app}-cli")
            with open(stub, "w") as f:
                f.write('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            os.chmod(stub, 0o755)
        self.env = dict(os.environ, HOME=self.home, XDG_RUNTIME_DIR=tmp.name,
                        PATH=f"{tmp.name}:{os.environ['PATH']}")
        self.runtime = tmp.name

    def run_it(self, *args, script=None):
        return subprocess.run([script or core.DEFAULTS["mcp_command"], *args], env=self.env,
                              capture_output=True, text=True)

    def moved(self, port):
        """A copy of the script with every port replaced by `port`."""
        with open(core.DEFAULTS["mcp_command"]) as f:
            text = f.read()
        for p in ("7990", "7991", "7992", "7993", "7980"):
            text = text.replace(f"port={p}", f"port={port}")
        path = os.path.join(self.runtime, "craft-mcp-test")
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, 0o755)
        return path

    def test_default_is_in_the_repo_and_runnable(self):
        self.assertTrue(os.access(core.DEFAULTS["mcp_command"], os.X_OK))
        self.assertTrue(os.access(os.path.join(core.BIN, "photocraft-control"), os.X_OK))

    def test_headless(self):
        with socket.socket() as s:  # a port nothing listens on
            s.bind(("127.0.0.1", 0))
            script = self.moved(s.getsockname()[1])
            roots = ["--automation-read-root", self.home, "--automation-write-root", self.home]
            for app in APPS:
                want = ["mcp"] + ([] if app in ("gridcraft", "lightcraft") else roots)
                self.assertEqual(self.run_it(app, script=script).stdout.splitlines(), want, app)

    def test_live(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(16)
            port = str(s.getsockname()[1])
            script = self.moved(port)
            for app in ("deckcraft", "gridcraft"):
                self.assertEqual(self.run_it(app, script=script).stdout.splitlines(), ["mcp", "--connect", port])
            for app in ("wordcraft", "lightcraft"):
                self.assertEqual(self.run_it(app, script=script).stdout.splitlines(),
                                 ["mcp", "--connect", f"127.0.0.1:{port}"])
            # PhotoCraft: live only with its token file
            self.assertIn("--automation-read-root", self.run_it("photocraft", script=script).stdout)
            token = os.path.join(self.runtime, "photocraft", f"control-{port}.token")
            os.mkdir(os.path.dirname(token))
            open(token, "w").close()
            self.assertEqual(self.run_it("photocraft", script=script).stdout.splitlines(),
                             ["mcp", "--bridge", f"127.0.0.1:{port}", "--control-token-file", token])

    def test_unknown_app(self):
        self.assertEqual(self.run_it("nope").returncode, 2)
        self.assertEqual(self.run_it().returncode, 2)


if __name__ == "__main__":
    unittest.main()
