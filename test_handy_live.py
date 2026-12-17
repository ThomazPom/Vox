
"""Verify ribbon layout with a virtual display."""

import os
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


class External(unittest.TestCase):
    def test_message_uses_external_renderer_without_a_desktop(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "caption.jsonl"
            command = [sys.executable, "-c", "import pathlib, sys; "
                       "pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())", str(output)]
            env = dict(os.environ, VOX_RIBBON=json.dumps(command), DISPLAY="", WAYLAND_DISPLAY="")
            result = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("handy-live.py")),
                 "--message", "Fixture", "Écoute\nlocale"],
                env=env, capture_output=True, timeout=6, check=True,
            )
            self.assertFalse(result.stderr)
            self.assertEqual([json.loads(line) for line in output.read_text().splitlines()], [
                {"mode": "Preview", "label": "Fixture", "text": "Écoute locale"},
            ])


@unittest.skipUnless(os.environ.get("VOX_TEST_DISPLAY"), "run under Xvfb")
class Width(unittest.TestCase):
    def test_controller_message(self):
        live = runpy.run_path(str(Path(__file__).with_name("handy-live.py")))
        with patch.dict(live["labels"], {"ready": "System ready"}):
            ribbon = live["Ribbon"](message=("A & B", "ready"))
        self.addCleanup(ribbon.win.destroy)
        self.assertEqual(ribbon.mode.get_text(), "●  A & B")
        self.assertEqual(ribbon.text.get_text(), "System ready")
        ribbon.paint("Preview", "<b>Text</b>\nonly", source="<test>")
        self.assertEqual(ribbon.mode.get_text(), "●  <test>")
        self.assertEqual(ribbon.text.get_text(), "<b>Text</b> only")

    def test_destination_and_transitions(self):
        live = runpy.run_path(str(Path(__file__).with_name("handy-live.py")))
        for label in ("Codex", "Here"):
            with self.subTest(label=label), patch.dict(os.environ, VOX_DEST=label, VOX_RIBBON="local"):
                with patch.object(live["GLib"], "timeout_add"), patch.object(live["GLib"], "idle_add"):
                    preview = live["Preview"](unittest.mock.Mock())
                self.addCleanup(preview.ribbon.close)
                self.assertIn(label + " · Listening", preview.ribbon.local.mode.get_text())
                preview.active = time.monotonic()
                for mode in live["COLORS"]:
                    preview.state = (mode, "")
                    preview.draft = "Hello"
                    self.assertTrue(preview.render())
                    self.assertIn(label + " · " + mode, preview.ribbon.local.mode.get_text())
                    self.assertEqual(preview.ribbon.local.text.get_text(), "Hello")

    def test_width_and_wrapping(self):
        live = runpy.run_path(str(Path(__file__).with_name("handy-live.py")))
        ribbon = live["Ribbon"]()
        self.addCleanup(ribbon.win.destroy)
        area = ribbon.area()
        margin = live["MARGIN"]
        widths = []
        for text in ("Hello", "Hello, how are you?", "A long test sentence. " * 60,
                     "Hello", ""):
            ribbon.paint("Preview" if text else "Listening", text)
            for _ in range(10):
                while live["Gtk"].events_pending():
                    live["Gtk"].main_iteration_do(False)
                time.sleep(0.01)
            width = ribbon.win.get_size().width
            widths.append(width)
            self.assertEqual(ribbon.win.get_position().root_x + width,
                             area.x + area.width - margin)
            if not text:
                self.assertLess(width, area.width // 2)
            elif len(text) > 140:
                self.assertEqual(width, area.width - 2 * margin)
                self.assertGreater(len(ribbon.text.get_text()), 140)
            else:
                self.assertLess(width, area.width // 2)
                self.assertFalse(ribbon.text.get_layout().is_ellipsized())
        short, medium, full, again, idle = widths
        self.assertTrue(idle < short < medium < full, widths)
        self.assertEqual(short, again)
