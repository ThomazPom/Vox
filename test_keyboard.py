"""Exercise physical keys and shortcut gestures without a real microphone."""

from concurrent.futures import Future
import fcntl
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).parent
with patch.dict(os.environ, XDG_RUNTIME_DIR="/run"):
    key = runpy.run_path(str(ROOT / "handy-key.py"))
stream = runpy.run_path(str(ROOT / "handy-stream.py"))


class Keyboard(unittest.TestCase):
    def test_repeat_guard_runs_before_the_handler(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder)
            (runtime / "key").symlink_to("/bin/echo")
            launcher = (ROOT / "vox").read_text().replace(
                'root="$HOME/.local/state/vox"', 'root="$XDG_RUNTIME_DIR"')
            self.assertIn('root="$XDG_RUNTIME_DIR"', launcher)

            def invoke():
                return subprocess.check_output(
                    ["/bin/sh", "-c", launcher, "vox", "key", "--physical", "above-tab"],
                    env=dict(os.environ, XDG_RUNTIME_DIR=folder), timeout=2, text=True)

            with (runtime / "vox-key").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(invoke(), "")
            self.assertEqual(invoke(), "--physical above-tab --locked\n")

    def test_key_positions(self):
        for name, code in (("above-tab", 41), ("scroll-lock", 70), ("f13", 183)):
            self.assertEqual(key["KEYS"][name], code)
            with patch("fcntl.ioctl", return_value=(1 << code).to_bytes(code // 8 + 1, "little")):
                self.assertTrue(key["pressed"](None, code))
            with patch("fcntl.ioctl", return_value=bytes(code // 8 + 1)):
                self.assertFalse(key["pressed"](None, code))

    def test_cold_hold(self):
        sender = dict(default_target=lambda: {"tid": "original"}, connect=Mock())
        voice = dict(Live=Mock(), transcribe=Mock(return_value="Clear"), clean_text=str.strip)
        with patch("subprocess.Popen"), patch("runpy.run_path", side_effect=[sender, voice]), \
                patch("time.monotonic_ns", side_effect=[100_000_000, 550_000_000]), \
                patch("select.select", return_value=([1], [], [])), \
                patch("os.read", side_effect=[b"first", b"last"]), patch("time.sleep"):
            take = key["cold_capture"](Mock(side_effect=[True, True, False]), 0)
            sender["connect"].assert_not_called()
            key["deliver"](take)
        voice["transcribe"].assert_called_once_with(b"firstlast")
        sender["connect"].assert_called_once_with(tid="original", text="Clear")

    def test_gestures(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Path(folder)
            (session / "presses").write_text("1000000000\n")
            marker = session / "held-1000000000"
            marker.touch()
            with patch("time.monotonic_ns", return_value=2000000000):
                self.assertEqual(stream["control"](session, 0), "holding")
                marker.rename(session / "release-1000000000")
                self.assertEqual(stream["control"](session, 0, consume=True), "ptt")
                self.assertEqual(stream["control"](session, 0), "record")

    def test_hot_hold_discards_previous_draft(self):
        frame = 0
        captured, sent = [], []
        actions = {30: "holding", 55: "ptt", 90: "manual"}
        def action():
            return "manual" if frame >= 90 else actions.get(frame, "record")
        def read(size):
            nonlocal frame
            frame += 1
            if 30 < frame < 55:
                actions[frame] = "holding"
            if frame > 92:
                return b""
            return bytes([frame if frame in (2, 3, 35, 40) else 0]) * size
        def submit(audio):
            captured.append(set(audio) - {0})
            job = Future()
            job.set_result("Draft" if len(captured) == 1 else "Clear")
            return job
        _, reason, _ = stream["capture"](Mock(read=read), any, action, submit,
                                          sent.append, consume=action)
        self.assertEqual(reason, "manual")
        self.assertEqual(captured, [{2, 3}, {35, 40}])
        self.assertEqual(sent, ["Clear"])
