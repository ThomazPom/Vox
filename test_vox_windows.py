from contextlib import nullcontext
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock


native = runpy.run_path(str(Path(__file__).with_name("vox_recorder.py")))


class NativeDictation(unittest.TestCase):
    def voice(self, handy=None):
        state = native["Dictation"].__new__(native["Dictation"])
        state.recognizer = Mock()
        state.handy = handy
        return state

    def test_preview_and_final_have_distinct_outputs_at_device_rate(self):
        voice = self.voice()
        voice.recognizer.feed.side_effect = ["brouillon", "phrase finale"]
        display = Mock()
        block = bytes(48000 // 2)
        outcome = voice.capture(nullcontext((48000, iter([block]))), lambda: None, display)
        self.assertEqual(outcome, "phrase finale")
        self.assertEqual(voice.recognizer.sample_rate, 48000)
        display.show.assert_any_call("Preview", "brouillon")
        display.show.assert_any_call("Draft", "phrase finale")

    def test_cancel_does_not_finalize_or_return_partial_text(self):
        voice = self.voice()
        voice.recognizer.feed.return_value = "brouillon"
        block = bytes(8000)
        decisions = iter([None, "cancel"])
        result = voice.capture(nullcontext((16000, iter([block]))),
                               lambda: next(decisions), Mock())
        self.assertIsNone(result)
        voice.recognizer.feed.assert_called_once_with(block)

    def test_controller_rejects_nonmatching_types_not_valid_device_names(self):
        event = b'{"event":"down","id":4,"source":"Microphone (USB)"}'
        self.assertEqual(native["controller_event"](event)["source"], "Microphone (USB)")
        with self.assertRaises(ValueError):
            native["controller_event"](event.replace(b'"id":4', b'"id":true'))


if __name__ == "__main__":
    unittest.main()
