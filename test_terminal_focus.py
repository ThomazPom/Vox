"""Verify terminal focus and Codex routing without sending text to a thread."""

import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

HERE = Path(__file__).parent
focus = runpy.run_path(str(HERE / "terminal_focus.py"))


class TerminalRouting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, XDG_RUNTIME_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.a, self.b = str(uuid4()), str(uuid4())
        self.first = self.panel("a", self.a)
        self.second = self.panel("b", self.b)

    def panel(self, name, tid):
        folder = self.root / ("vox-terminal." + name)
        folder.mkdir()
        (folder / "focus.pid").write_text(str(os.getpid()))
        title = focus["Titles"](folder)
        data = b"\x1b]0;" + tid[:29].encode() + b"... | Example\x07"
        result = b"".join(title.feed(bytes([byte])) for byte in data)
        self.assertEqual(result, b"\x1b]0;Example\x07")
        return focus["TerminalFocus"](folder)

    def test_paste_and_focus_loss_do_not_redirect_the_next_take(self):
        self.first.feed(b"\x1b[I")
        self.second.feed(b"\x1b[O")
        for byte in b"\x1b[200~\x1b[I\x1b[201~":
            self.second.feed(bytes([byte]))
        self.assertEqual(focus["focused_prefix"](), self.a[:29])
        self.second.feed(b"\x1b[")
        self.second.feed(b"I")
        self.first.feed(b"\x1b[O")
        self.second.feed(b"\x1b[O")
        self.assertEqual(focus["focused_prefix"](), self.b[:29])

    def test_never_fall_back_to_another_window(self):
        self.first.feed(b"\x1b[I")
        with self.assertRaises(ValueError):
            focus["focused_prefix"]()
        self.second.feed(b"\x1b[I")
        title = focus["Titles"](self.second.path.parent)
        title.feed(b"\x1b]2;Picker\x1b\\")
        with self.assertRaises(ValueError):
            focus["focused_prefix"]()
        side = str(uuid4())
        title.feed(b"\x1b]2;" + side.encode() + b" | Side\x1b\\")
        self.assertEqual(focus["focused_prefix"](), side[:29])

    def test_sender_matches_the_focused_client_to_the_provider(self):
        self.first.feed(b"\x1b[I")
        self.second.feed(b"\x1b[O")
        sender = runpy.run_path(str(HERE / "handy-codex.py"))
        ui = runpy.run_path(str(HERE / "codex_ui.py"))
        state = ui["State"]()
        for tid in (self.a, self.b):
            state.handle(dict(action="view", tid=tid, cwd="/project"))
        ui.update(settings=lambda: dict(target="terminal", socket=None), request=state.handle)
        with patch("runpy.run_path", side_effect=[ui, focus, ui, focus]):
            self.assertEqual(sender["default_target"]()["tid"], self.a)
            self.second.feed(b"\x1b[I")
            self.assertEqual(sender["default_target"]()["tid"], self.b)
