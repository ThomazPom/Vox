"""Verify standalone controller input without a real microphone or delivery."""
import io
import os
from concurrent.futures import Future
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

stream = runpy.run_path(str(Path(__file__).with_name("handy-stream.py")))


class Continuous(unittest.TestCase):
    def test_pipe(self):
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        controller = stream["Controller"](reader)
        os.write(writer, b"se")
        self.assertEqual(controller(), "record")
        os.write(writer, b"nd\n")
        self.assertEqual(controller(), "manual")
        self.assertEqual(controller(consume=True), "manual")
        self.assertEqual(controller(), "record")
        os.write(writer, b"send\nclear\n")
        self.assertEqual(controller(consume=True), "clear")
        os.write(writer, b"send\n")
        os.close(writer)
        controller()
        self.assertEqual(controller(consume=True), "cancel")

    def test_send_clear_keep_listening(self):
        source = io.BytesIO(bytes(stream["FRAME"] * 110))
        events = {0: "manual", 20: "manual", 40: "clear", 62: "manual", 84: "cancel"}
        output = []

        def check():
            return events.get(source.tell() // stream["FRAME"], "record")

        def submit(audio):
            future = Future()
            future.set_result("A sentence")
            return future

        capture = stream["capture"]
        with patch.dict(capture.__globals__, SOURCE="example"):
            result = capture(source, lambda _: True, check, submit, output.append, consume=check)
        self.assertEqual(result[1], "cancel")
        self.assertEqual(output, ["A sentence", "A sentence"])
