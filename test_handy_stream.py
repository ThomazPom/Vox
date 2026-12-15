
"""Check timing, wake phrases and cancellation without audio devices."""

import io
import json
from concurrent.futures import Future
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch


voice = runpy.run_path(str(Path(__file__).with_name("handy-stream.py")))


class Ribbon(unittest.TestCase):
    def test_quiet_start(self):
        record = voice["record"]
        for exited in (None, 1):
            ribbon = Mock(ready=False)
            ribbon.child.poll.return_value = exited
            notice = Mock()
            check = Mock(side_effect=["record", "record", "record", "cancel", "cancel", "cancel"])
            with patch.dict(record.__globals__, live=ribbon, notice=notice, detector=lambda: any,
                            control=check, tone=Mock()), patch("subprocess.Popen") as launch:
                mic = launch.return_value.__enter__.return_value
                mic.stdout.read.return_value = bytes(voice["FRAME"])
                record(None, 0, {})
            self.assertEqual(notice.call_count, int(exited is not None))

    def test_independent_capture(self):
        with patch("subprocess.Popen") as launch:
            launch.return_value.poll.return_value = None
            display = voice["Live"]()
        try:
            self.assertFalse(display.event("Listening"))
            self.assertFalse(display.ready)
        finally:
            display.close()

    def test_preview_and_countdown(self):
        with patch("subprocess.Popen") as launch:
            launch.return_value.poll.return_value = None
            display = voice["Live"]()
        display.close()
        display.event = Mock(return_value=True)
        display.put = Mock(return_value=True)
        t = voice["Triggers"](self.fail, {"rejected_endings": 0})
        block = bytes(voice["FRAME"])
        display.update(block, 0, None, None, t, False)
        display.event.assert_called_with("Listening", "", "")
        display.update(block, 3, 3, None, t, False)
        display.event.assert_called_with("Preview", "", "")
        display.put.assert_called_once_with(b"A" + block * 2)
        display.update(block, 18, None, True, t, False)
        display.event.assert_called_with("Processing", "", "")
        t.recognize("Phrase, send.", 25, False)
        display.update(block, 87, None, None, t, False)
        display.event.assert_called_with("Sending", "Phrase", "  2.0 s")
        self.assertEqual(t.draft, "Phrase, send.")


class Gestures(unittest.TestCase):
    def test_double_tap(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / "take"
            session.mkdir()
            started = 1_000_000_000
            check = voice["control"]
            with patch("time.monotonic_ns", return_value=4_000_000_000):
                self.assertEqual(check(session, started), "record")
                for keys, expected in [
                    ("1300000000", "cancel"),
                    ("3800000000", "pending"),
                    ("3000000000", "manual"),
                    ("3000000000\n3499999999", "cancel"),
                    ("3000000000\n3500000000", "manual"),
                ]:
                    (session / "presses").write_text(keys)
                    self.assertEqual(check(session, started), expected)

    def test_final_pause_and_resume(self):
        frame = voice["FRAME"]
        silence = bytes(frame * (voice["PAUSE"] + 1))
        word = b"\x00\x10" * (frame // 2 * 24)
        body = word * 3
        for pcm, results, expected in [
            (word + silence, ["Send."], None),
            (body + word + silence, ["Test, send ?"], "Test"),
            (body + word + silence, ["This is a test send."], "This is a test"),
            (body + silence + word, ["Test.", "next"], None),
            (body + silence + word + silence, ["Test.", "Send."], "Test."),
            (body + silence[:-frame] + word + silence,
             ["Test, send.", "Second sentence."], None),
            (body + silence[:-2*frame] + word + silence,
             ["Test, send a message."], None),
        ]:
            def submit(_):
                result = Future()
                result.set_result(results.pop(0))
                return result
            stats = {}
            messages = []
            _, action, _ = voice["capture"](
                io.BytesIO(pcm + bytes(frame * voice["WAIT"])), any, lambda: "record",
                submit, messages.append, stats)
            self.assertEqual(messages, [expected] if expected else [])
            self.assertEqual(action, "timeout")
            self.assertTrue(stats["speech"])
            self.assertEqual(stats["errors"], 0)
            self.assertEqual(stats["resumptions"], int(pcm == body + silence[:-frame] + word + silence))
            self.assertEqual(stats["analyses"], stats["rejected_endings"] + len(messages)
                             + stats["discarded"])
            self.assertTrue(all(isinstance(value, (int, bool)) for value in stats.values()))

    def test_overlap_during_transcription(self):
        frame = voice["FRAME"]
        pause = bytes(frame * voice["PAUSE"])
        first = bytes([1]) * frame * 18 + pause
        second = bytes([2]) * frame * 30 + pause
        stream = io.BytesIO(first + second + bytes(frame * 6))
        outputs, inputs = [], []
        slow = Future()

        def speech(block):
            if stream.tell() == len(first) + frame * 10:
                slow.set_result("One, send now.")
            return any(block)

        def submit(audio):
            inputs.append(audio)
            if len(inputs) == 1:
                return slow
            result = Future()
            result.set_result("Two, send now.")
            return result

        def check():
            return "manual" if len(outputs) == 2 else "record"

        audio, action, draft = voice["capture"](stream, speech, check, submit, outputs.append)
        self.assertEqual(draft, "")
        self.assertEqual(inputs, [first, second])
        self.assertEqual(outputs, ["One", "Two"])
        self.assertEqual((audio, action), (b"", "manual"))

    def test_single_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / "take"
            session.mkdir()
            path = session.with_suffix(".json")
            for state in ["voice", "cancelled"]:
                voice["report"](session, {"stop": state})
                self.assertEqual(json.loads(path.read_text()), {"stop": state})
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertFalse(list(session.iterdir()))

    def test_three_sentences_under_load(self):
        frame = voice["FRAME"]
        pause = bytes(frame * voice["PAUSE"])
        parts = [bytes([n]) * frame * 22 + pause for n in range(1, 4)]
        stream = io.BytesIO(b"".join(parts) + bytes(frame * 4))
        outputs, inputs = [], []
        slow = Future()

        def speech(block):
            if stream.tell() == len(parts[0]) * 3:
                slow.set_result("One, send now.")
            return any(block)

        def submit(audio):
            inputs.append(audio)
            if len(inputs) == 1:
                return slow
            result = Future()
            result.set_result("Two, send now." if len(inputs) == 2 else "Three, send now.")
            return result

        voice["capture"](stream, speech, lambda: "record", submit, outputs.append)
        self.assertEqual(inputs, parts)
        self.assertEqual(outputs, ["One", "Two", "Three"])

    def test_deadline(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        t.recognize("Test send.", 10, False)
        self.assertEqual(voice["WAIT"] * voice["FRAME"], 4 * 16000 * 2)
        t.tick(134, None)
        self.assertEqual(messages, [])
        t.recognize("...", 134, False)
        t.tick(135, None)
        t.tick(136, None)
        self.assertEqual(messages, ["Test"])
        t.recognize("Another message, send.", 150, False)
        t.tick(330, 274)
        self.assertEqual(messages, ["Test"])
        t.recognize("actually no", 325, False)
        t.tick(500, None)
        self.assertEqual(messages, ["Test"])
        self.assertIn("actually no", t.draft)

    def test_sliding_window(self):
        frame = voice["FRAME"]
        window = voice["WINDOW"]
        self.assertEqual(window * frame, 300 * 16000 * 2)
        word = bytes([1]) * frame * 20
        pcm = (word + bytes(frame * 7500) + word + bytes(frame * 3750) + word
               + bytes(frame * 40))
        stream = io.BytesIO(pcm)
        results = iter(["Expired.", "Still here.", "Next, send now."])
        outputs = []
        stats = {}

        def submit(_):
            result = Future()
            result.set_result(next(results))
            return result

        def check():
            return "manual" if outputs else "record"

        self.assertEqual(voice["capture"](stream, any, check, submit, outputs.append, stats),
                         (b"", "manual", ""))
        self.assertEqual(outputs, ["Still here. Next"])
        self.assertEqual(stats["expired"], 1)

    def test_expiry_during_delay(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0, "expired": 0})
        window = voice["WINDOW"]
        t.recognize("Old.", 0, False)
        t.recognize("Recent, send.", window - 60, False)
        t.expire(window)
        self.assertIn("Old", t.draft)
        t.expire(window + 1)
        t.tick(window + 65, None)
        self.assertEqual(messages, ["Recent"])

    def test_manual_after_six_quiet_minutes(self):
        frame = voice["FRAME"]
        stream = io.BytesIO(bytes([1]) * frame * 20 + bytes(frame * 11250))
        def check():
            return "manual" if stream.tell() >= frame * 11200 else "record"
        def submit(_):
            result = Future()
            result.set_result("Forget this.")
            return result
        self.assertEqual(voice["capture"](stream, any, check, submit, self.fail),
                         (b"", "manual", ""))

    def test_immediate_send(self):
        for top in ["Send now", "send now", "send now", "send, now", "send now"]:
            messages = []
            t = voice["Triggers"](messages.append, {"rejected_endings": 0})
            t.recognize(f"Hello, {top}. Next", 1, False)
            self.assertEqual(messages, ["Hello"])
            self.assertEqual(t.draft, "Next")
            t.recognize("send now", 20, False)
            self.assertEqual(messages, ["Hello", "Next"])
            self.assertIsNone(t.delayed)

    def test_two_variants(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        t.recognize("Let me try, send now. Next. Send now.", 100, False)
        self.assertEqual(messages, ["Let me try", "Next."])
        self.assertEqual(t.draft, "")

    def test_standalone_clear(self):
        messages = []
        stats = {"rejected_endings": 0}
        t = voice["Triggers"](messages.append, stats)
        with patch("subprocess.Popen") as popup:
            for text in ["Do you know the word clear?", "That is clear.",
                         "Clear the draft.", "Clearance.", "Never say Clear."]:
                t.recognize(text, 0, False)
                self.assertIn(text, t.draft)
            popup.assert_not_called()
            t.recognize("« CLEAR ! »", 35, False)
            popup.assert_not_called()
        self.assertEqual(t.draft, "")
        self.assertEqual(stats["clears"], 1)
        self.assertEqual(messages, [])

    def test_baby_without_pause(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        t.recognize("First sentence baby second sentence BABY. Third", 123, False)
        self.assertEqual(messages, ["First sentence", "second sentence"])
        self.assertEqual(t.draft, "Third")
        t.recognize("Baby !", 200, True)
        self.assertEqual(messages[-1], "Third")
        t.recognize("Baby.", 250, False)
        t.recognize("The word baby means infant. Baby-sitter, babyface.", 320, False)
        self.assertEqual(len(messages), 3)
        self.assertIn("infant", t.draft)

    def test_hey_vox(self):
        for wake in ["Hey Vox", "Hi vox", "hello vox", "Hi vox", "Hi vox",
                     "Hey Codex", "Hi codex", "hello codex", "Hi Codex"]:
            messages = []
            stats = {"rejected_endings": 0}
            t = voice["Triggers"](messages.append, stats)
            t.recognize("Previous draft, send.", 0, False)
            with patch("subprocess.Popen"):
                t.recognize(wake + ", check this baby.", 70, False)
                t.tick(200, None)
            self.assertEqual(messages, ["check this"])
            self.assertEqual(stats["discarded"], 1)
            self.assertEqual(stats["clears"], 1)
            self.assertFalse(t.draft)

    def test_hey_codex(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        for text in ("Codex", "Codex", "I say Codex.", "I see hi codex.", "It said hi codex"):
            t.recognize(text, 0, False)
            self.assertIsNone(t.delayed)
        t.recognize("Hey, Codex ! Check this.", 10, False)
        self.assertEqual(t.addressed, "Codex")
        t.tick(134, None)
        self.assertFalse(messages)
        t.tick(135, None)
        self.assertEqual(messages, ["Check this."])
        self.assertIsNone(t.addressed)
        t.recognize("Hey Vox !", 150, False)
        self.assertEqual(t.addressed, "Vox")

    def test_wake_and_mentions(self):
        t = voice["Triggers"](self.fail, {"rejected_endings": 0})
        with patch("subprocess.Popen") as popup:
            t.recognize("I will say Hey Vox.", 0, False)
            t.recognize("Ten shows.", 60, False)
            popup.assert_not_called()
            self.assertIn("Ten shows.", t.draft)
            t.recognize("Hey, Vox !", 120, False)
            self.assertFalse(t.draft)
            popup.assert_not_called()

    def test_resumption_and_noise(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        with patch("subprocess.Popen"):
            t.recognize("Hi vox, first part", 0, False)
        t.tick(124, None)
        t.tick(140, 123)
        self.assertFalse(messages)
        t.recognize("and the rest.", 150, False)
        t.recognize("Mm- Oh.", 200, False)
        t.tick(274, None)
        self.assertFalse(messages)
        t.tick(275, None)
        t.recognize("Another conversation later.", 300, False)
        t.tick(500, None)
        self.assertEqual(messages, ["first part and the rest."])

    def test_wake_and_filler(self):
        frame = voice["FRAME"]
        word = bytes([1]) * frame * 18
        for wake in ["Hey Vox", "Hi vox", "Hello vox", "Hey Codex", "hi codex",
                     "Hey Codex", "hi codex"]:
            pcm = word + bytes(frame * 70) + word + bytes(frame * 160)
            stream = io.BytesIO(pcm)
            results = iter([f"Oh. {wake}, check this.", "-Huh. Mm- Oh. Hey! Yeah."])
            messages = []
            def submit(_):
                result = Future()
                result.set_result(next(results))
                return result
            def send(body):
                messages.append((body, (stream.tell() - len(word)) / 32000))
            with patch("subprocess.Popen"):
                voice["capture"](stream, any, lambda: "record", submit, send)
            self.assertEqual(messages, [("check this.", 4.0)])

    def test_isolated_fillers(self):
        clean = voice["clean_text"]
        self.assertEqual(clean("Oh. Hey. Send. Mm- Oh."), "Send.")
        self.assertEqual(clean("Yes. No. Hey Jude. Oh boy!"), "Yes. No. Hey Jude. Oh boy!")
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        t.recognize("A test, thanks vox. Mm.", 90, False)
        self.assertEqual(messages, ["A test"])

    def test_wake_alone(self):
        for name, gap in (("Vox", 90), ("Vox", 150), ("Codex", 90), ("Codex", 150)):
            messages = []
            t = voice["Triggers"](messages.append, {"rejected_endings": 0})
            t.recognize("Previous draft, send.", -30, False)
            t.recognize(f"Hey {name} !", 0, False)
            self.assertEqual(t.draft, "")
            self.assertEqual(t.addressed, name)
            t.tick(gap, None)
            self.assertFalse(messages)
            t.recognize("Question.", gap + 10, False)
            t.tick(300, None)
            self.assertEqual(messages, ["Question."] if gap < 125 else [])

    def test_thanks_codex(self):
        for end in ("thanks Codex", "Thanks, Codex !", "THANKS CODEX."):
            messages = []
            t = voice["Triggers"](messages.append, {"rejected_endings": 0})
            t.recognize("Hi codex, first question.", 0, False)
            t.recognize(end, 50, True)
            self.assertEqual(messages, ["first question."])
            t.tick(200, None)
            t.recognize("Another, " + end, 220, False)
            self.assertEqual(messages, ["first question.", "Another"])
            self.assertFalse(t.draft)

    def test_thanks_vox_and_clear(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        with patch("subprocess.Popen"):
            t.recognize("Hey Vox, forget this.", 0, False)
            t.recognize("Clear.", 35, False)
            t.tick(150, None)
            t.recognize("hello vox, a question", 160, False)
            t.recognize("Thanks, vox !", 205, False)
            self.assertEqual(messages, ["a question"])
            t.recognize("Another, thanks Vox.", 230, False)
            t.recognize("Some voices are missing.", 270, False)
            t.tick(480, None)
            self.assertEqual(messages, ["a question", "Another"])

    def test_baby_confirms_once(self):
        messages = []
        t = voice["Triggers"](messages.append, {"rejected_endings": 0})
        t.recognize("Question, send.", 30, False)
        t.recognize("Baby.", 90, True)
        t.tick(200, None)
        self.assertEqual(messages, ["Question"])
        self.assertFalse(t.draft)

    def test_clear_during_delay(self):
        frame = voice["FRAME"]
        word = bytes([1]) * frame * 15
        pcm = word + bytes(frame * 120) + word + bytes(frame * 140) + word + bytes(frame * 20)
        results = iter(["Previous sentence, send.", "Clear.", "Next, send now."])
        def submit(_):
            result = Future()
            result.set_result(next(results))
            return result
        stats = {}
        messages = []
        with patch("subprocess.Popen"):
            voice["capture"](io.BytesIO(pcm), any, lambda: "record", submit, messages.append, stats)
        self.assertEqual(messages, ["Next"])
        self.assertEqual(stats["discarded"], 1)
        self.assertEqual(stats["clears"], 1)
        self.assertEqual(stats["delayed"], 0)

    def test_ambiguous_last_second(self):
        frame = voice["FRAME"]
        word = bytes([1]) * frame * 15
        for suffix, expected in [("...", ["Test"]), ("no", [])]:
            pcm = word + bytes(frame * 120) + word + bytes(frame * 140)
            results = iter(["Test send.", suffix])
            def submit(_):
                result = Future()
                result.set_result(next(results))
                return result
            messages = []
            voice["capture"](io.BytesIO(pcm), any, lambda: "record", submit, messages.append)
            self.assertEqual(messages, expected)

    def test_final_confirmation(self):
        for text in ["Do not send the message.", "I want to send it.",
                     "Do not send.", "Say nothing, send.", "Send."]:
            self.assertIsNone(voice["command_text"](text, True))
        for word in ["Send.", "send !", "SEND"]:
            self.assertEqual(voice["command_text"]("Hello. " + word, False), "Hello.")
        for prefix in ["Now colon", "Now colon:", "Now,"]:
            self.assertEqual(voice["command_text"](prefix + " send.", False), "Now")
        for text in ["The message to send.", "I do not want to send.",
                     "I already send.", "Can I send it?",
                     "It should send.", "I will send."]:
            self.assertIsNone(voice["command_text"](text, False))
        self.assertEqual(voice["command_text"]("It works send.", False), "It works")
