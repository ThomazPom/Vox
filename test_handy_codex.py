
"""Verify target selection and races during delivery."""

import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
import uuid
from unittest.mock import Mock, patch


connector = runpy.run_path(str(Path(__file__).with_name("handy-codex.py")))
PROJECT = "/example/Codex"
active = {"thread": {"id": "test", "cwd": PROJECT,
                     "status": {"type": "active"}}}
idle = {"thread": {**active["thread"], "status": {"type": "idle"}}}
latest = {"data": [{"id": "now", "status": "inProgress"}]}


def deliver(rpc, tid, text):
    return connector["deliver"](rpc, tid, text, PROJECT)


class Routing(unittest.TestCase):
    def test_active(self):
        rpc = Mock(side_effect=[active, latest, {"turnId": "now"}])
        deliver(rpc, "test", "Correction")
        self.assertEqual([call.args[0] for call in rpc.call_args_list],
                         ["thread/read", "thread/turns/list", "turn/steer"])
        self.assertEqual(rpc.call_args.kwargs["expectedTurnId"], "now")

    def test_finished_during_submission(self):
        refused = connector["Rejected"](-32600, "no active turn to steer")
        rpc = Mock(side_effect=[active, latest, refused, idle, {"turn": {"status": "inProgress"}}])
        deliver(rpc, "test", "Correction")
        self.assertEqual(rpc.call_args.args[0], "turn/start")
        self.assertEqual(rpc.call_args.kwargs["clientUserMessageId"],
                         rpc.call_args_list[2].kwargs["clientUserMessageId"])

    def test_no_retry_after_timeout(self):
        rpc = Mock(side_effect=[active, latest, TimeoutError()])
        with self.assertRaises(TimeoutError):
            deliver(rpc, "test", "Correction")
        self.assertEqual(rpc.call_count, 3)

    def test_no_redirection(self):
        rpc = Mock(return_value=active)
        with self.assertRaises(ValueError):
            deliver(rpc, "other", "Correction")
        self.assertEqual(rpc.call_count, 1)

    def test_same_name_in_another_directory(self):
        rpc = Mock(return_value=active)
        with self.assertRaises(ValueError):
            connector["deliver"](rpc, "test", "Correction", "/elsewhere/Codex")
        self.assertEqual(rpc.call_count, 1)

    def test_recheck_on_retry(self):
        other = {"thread": {**idle["thread"], "cwd": "/elsewhere/project"}}
        rpc = Mock(side_effect=[active, {"data": []}, other])
        with self.assertRaises(ValueError):
            deliver(rpc, "test", "Correction")
        self.assertEqual(rpc.call_args.args[0], "thread/read")


class Binding(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.path = self.root / "state" / "target.json"
        self.check = Mock()
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=tmp.name))
        self.enterContext(patch.dict(connector["bind"].__globals__, STATE=self.path.parent,
                                     TARGET=self.path, connect=self.check))
        self.config = connector["target"](PROJECT, str(uuid.uuid4()), "/run/example.sock")

    def test_check_does_not_send(self):
        connector["bind"](self.config)
        self.assertEqual(connector["read_target"](), self.config)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.check.assert_called_once_with(**self.config)

    def test_no_default(self):
        with self.assertRaises(FileNotFoundError):
            connector["read_target"]()

    def test_failed_bind_preserves_previous_target(self):
        connector["bind"](self.config)
        self.check.side_effect = ValueError()
        with self.assertRaises(ValueError):
            connector["bind"]({**self.config, "cwd": "/other"})
        self.assertEqual(connector["read_target"](), self.config)

    def test_block_changes_during_capture(self):
        (self.root / "vox-stream").mkdir()
        with self.assertRaises(RuntimeError):
            connector["bind"](self.config)
        self.check.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_only_one_take_here_then_codex(self):
        connector["bind"](self.config)
        session = self.root / "take"
        other = dict(cwd="/example/test", tid=str(uuid.uuid4()))
        with patch.dict(os.environ, VOX_HERE=json.dumps(other)):
            self.assertEqual(connector["select"](session), "Here")
        with patch.dict(os.environ, VOX_LIVE="1", RUNTIME_DIRECTORY=str(session)):
            self.assertEqual(connector["current"]()["tid"], other["tid"])
            (session / "target.json").unlink()
            with self.assertRaises(FileNotFoundError):
                connector["current"]()
        self.assertEqual(connector["select"](self.root / "next"), "Codex")
        self.assertEqual(connector["read_target"](), self.config)

    def test_other_project(self):
        connector["bind"]({**self.config, "cwd": "/other"})
        self.assertEqual(connector["read_target"]()["cwd"], "/other")
