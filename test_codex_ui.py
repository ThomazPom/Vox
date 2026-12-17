"""Exercise the MCP footer and thread routing without a real microphone or chat."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4


MODULE = Path(__file__).with_name("codex_ui.py")
ui = runpy.run_path(str(MODULE))
A, B = str(uuid4()), str(uuid4())


def view(thread):
    return {"action": "view", "tid": thread, "cwd": "/projects/vox"}


class Routing(unittest.TestCase):
    def test_select_by_terminal_prefix_does_not_follow_the_last_to_refresh(self):
        state = ui["State"]()
        state.handle(view(A))
        state.handle(view(B))
        self.assertEqual(state.handle({"action": "select", "prefix": A[:29]})["tid"], A)
        with self.assertRaises(ValueError):
            state.handle({"action": "select", "prefix": "missing"})
        state.handle(dict(view(A), cwd="/another/workspace"))
        with self.assertRaises(ValueError):
            state.handle({"action": "select", "prefix": A[:29]})

    def test_only_one_fresh_thread_can_be_selected(self):
        state = ui["State"]()
        with patch.object(time, "monotonic", side_effect=[10, 11, 12, 13, 14.5, 14.6]):
            state.handle(view(A))
            self.assertEqual(state.handle({"action": "select"})["tid"], A)
            state.handle(view(B))
            with self.assertRaises(ValueError):
                state.handle({"action": "select"})
            state.handle(view(B))
            self.assertEqual(state.handle({"action": "select"})["tid"], B)

    def test_native_target_uses_the_cwd_and_local_socket(self):
        sender = runpy.run_path(str(MODULE.with_name("handy-codex.py")))
        with patch("runpy.run_path", return_value={
            "settings": lambda: {"target": "codex", "socket": "/home/test/control"},
            "request": lambda _: {"tid": A, "cwd": "/different/host"},
        }):
            self.assertEqual(sender["default_target"](),
                             {"tid": A, "cwd": "/different/host", "socket": "/home/test/control"})

    def test_native_target_passes_only_the_displayed_thread_to_the_launcher(self):
        sender = runpy.run_path(str(MODULE.with_name("handy-codex.py")))
        route = Mock(return_value=b"/run/launcher/voice/ui\n")
        with patch("runpy.run_path", return_value={
            "settings": lambda: {"target": "codex", "socket": None, "socket_resolver": "/home/test/resolver"},
            "request": lambda _: {"tid": A, "cwd": "/different/host"},
        }), patch.dict(sender["default_target"].__globals__, run_resolver=route):
            self.assertEqual(sender["default_target"]()["socket"], "/run/launcher/voice/ui")
        route.assert_called_once_with(Path("/home/test/resolver"), A, "/different/host")

    def test_only_the_recording_thread_sees_captions(self):
        state = ui["State"]()
        take, newer = str(uuid4()), str(uuid4())
        state.handle({"action": "caption", "tid": A, "take": take, "text": "old"})
        state.handle({"action": "caption", "tid": A, "take": newer, "text": "new"})
        state.handle({"action": "clear", "tid": A, "take": take})
        self.assertIsNone(state.handle(view(B)))
        self.assertEqual(state.handle(view(A)), "new")
        state.handle({"action": "clear", "tid": A, "take": newer})
        self.assertIsNone(state.handle(view(A)))

    def test_preview_expires_after_a_crash(self):
        state = ui["State"]()
        with patch.object(time, "monotonic", side_effect=[10, 12, 15]):
            state.handle({"action": "caption", "tid": A, "take": str(uuid4()), "text": "Draft"})
            self.assertEqual(state.handle(view(A)), "Draft")
            self.assertIsNone(state.handle(view(A)))


class MCP(unittest.TestCase):
    def test_provider_and_bridge_round_trip(self):
        with tempfile.TemporaryDirectory() as runtime:
            env = dict(os.environ, XDG_RUNTIME_DIR=runtime)
            endpoint = Path(runtime) / "vox-codex.sock"
            server = subprocess.Popen([sys.executable, "-B", MODULE, "bridge"], env=env)
            try:
                for _ in range(50):
                    if endpoint.is_socket():
                        break
                    time.sleep(0.02)
                self.assertEqual(endpoint.stat().st_mode & 0o777, 0o700)
                with patch.dict(os.environ, XDG_RUNTIME_DIR=runtime):
                    live = runpy.run_path(str(MODULE.with_name("handy-live.py")))
                    with patch.object(live["GLib"], "timeout_add"), patch.object(live["GLib"], "idle_add"):
                        preview = live["Preview"](Mock(), "codex")
                    self.assertIsNone(preview.ribbon)
                    preview.caption = ui["Caption"](A)
                    preview.state = ("Preview", "")
                    preview.partial = "Bonjour"
                    preview.render()
                messages = [
                    {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                    {"method": "notifications/initialized"},
                    {"id": 2, "method": "tools/list"},
                ]
                for i, tid in enumerate((A, B), 3):
                    messages.append({"id": i, "method": "resources/read", "params": {
                        "uri": ui["URI"], "_meta": {ui["META"]: {"thread": {
                            "id": tid, "workspace": {"cwd": "/projects/vox"}}}}}})
                output = subprocess.check_output([sys.executable, "-B", MODULE, "provider", "--bridge", endpoint],
                                                 input="".join(json.dumps(m) + "\n" for m in messages),
                                                 text=True, timeout=5)
                initial, tools, match, other = (json.loads(row)["result"] for row in output.splitlines())
                self.assertIn("resources", initial["capabilities"])
                entry = tools["tools"][0]["_meta"]["openai/ui"]["entrypoints"][0]
                self.assertEqual(entry, {"type": "statusline", "resourceUri": ui["URI"]})
                item = json.loads(match["contents"][0]["text"])
                self.assertEqual(item["children"], ["Vox · Preview · Bonjour"])
                self.assertIsNone(json.loads(other["contents"][0]["text"]))
                with patch.dict(os.environ, XDG_RUNTIME_DIR=runtime):
                    preview.caption.close()
                self.assertIsNone(ui["request"](view(A), endpoint))
            finally:
                server.terminate()
                server.wait(timeout=2)
