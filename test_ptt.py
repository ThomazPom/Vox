"""Check press-time routing, cancellation and language selection offline."""

import asyncio
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parent
ptt = runpy.run_path(str(ROOT / "ptt.py"))
language = runpy.run_path(str(ROOT / "language.py"))


class MockMic:
    def __init__(self):
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data(bytes(6400))
        self.returncode = None

    def terminate(self):
        self.stdout.feed_eof()
        self.returncode = 0

    kill = terminate

    async def wait(self):
        return self.returncode


class Capture(unittest.IsolatedAsyncioTestCase):
    async def take(self, end):
        reader = asyncio.StreamReader()
        press = dict(event="down", source="bluez_input.test.0", id=4)
        if end:
            reader.feed_data(json.dumps({**press, **end}).encode() + b"\n")
        reader.feed_eof()
        mic = MockMic()
        with patch("asyncio.create_subprocess_exec", return_value=mic) as start:
            result = await ptt["capture"](reader, press, lambda: "original")
        self.assertIn("--device=bluez_input.test.0", start.call_args.args)
        self.assertIsNotNone(mic.returncode)
        return result

    async def test_release(self):
        self.assertEqual(await self.take(dict(event="up")), ("original", bytes(6400)))

    async def test_cancel_disconnect_and_mismatch(self):
        for end in (None, dict(event="cancel"), dict(event="up", id=5),
                    dict(event="up", source="other")):
            self.assertIsNone(await self.take(end))

    async def test_invalid_source(self):
        with self.assertRaises(ValueError):
            await ptt["capture"](None, dict(event="down", id=1, source="other.monitor"), None)


class Settings(unittest.TestCase):
    def test_auto_and_explicit_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with patch.dict("os.environ", LC_ALL="fr_FR.UTF-8"):
                self.assertEqual(language["load"]("auto", directory)[0], "en")
                with self.assertRaises(ValueError):
                    language["load"]("fr", directory)
                (directory / "fr.json").write_text('{"patterns":{},"labels":{"Sent":"OK"}}')
                self.assertEqual(language["load"]("auto", directory)[1]["Sent"], "OK")
                self.assertEqual(language["load"]("en", directory)[1], {})

    def test_assistant_name(self):
        self.assertEqual(language["assistant"]("Blue Bird"), "Blue Bird")
        for value in ("", ".*", "<b>", "a" * 33):
            with self.assertRaises(ValueError):
                language["assistant"](value)

    def test_custom_grammar(self):
        stream = runpy.run_path(str(ROOT / "handy-stream.py"))
        compile_pattern = stream["pattern"]
        with patch.dict(compile_pattern.__globals__, assistant="Blue Bird"):
            wake = compile_pattern("WAKE", stream["WAKE"].pattern)
            self.assertIsNotNone(wake.match("Hey Blue Bird, test"))
            self.assertIsNone(wake.match("Hey Vox, test"))
            end = compile_pattern("DIRECT", stream["DIRECT"].pattern)
            self.assertTrue(end.search("Hello, thanks Blue Bird."))
