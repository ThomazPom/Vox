"""Vox recorder and push-to-talk controller for Windows and Linux."""

import argparse
from contextlib import contextmanager
import json
from functools import partial
import os
from pathlib import Path
from queue import Empty, Full, Queue
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import wave

from kroko import Kroko
import models
import pulse_capture
import ribbon


ROOT = Path(__file__).resolve().parent
LIMIT = 300
SLICE = 0.04


def notice(message):
    print(f"Vox: {message}", file=sys.stderr, flush=True)


class Display:
    def __init__(self, enabled):
        self.output = None
        if enabled:
            command, _ = ribbon.selection(ROOT)
            if command is None and sys.platform == "linux":
                command = ["/usr/bin/python3", str(ROOT / "handy-live.py"), "--render"]
            if command:
                try:
                    self.output = ribbon.ExternalRibbon(command)
                except OSError as error:
                    notice(f"ribbon unavailable: {error}")

    def show(self, mode, text=""):
        if self.output:
            try:
                self.output.paint(mode, f"Vox · {mode}", text[-768:])
            except OSError as error:
                notice(f"ribbon unavailable: {error}")
                self.close()

    def close(self):
        if self.output:
            self.output.close()
            self.output = None


@contextmanager
def microphone(source):
    import sounddevice as sd
    device = None if source == "default" else int(source) if source.isdecimal() else source
    if device is None:
        device = next((api["default_input_device"] for api in sd.query_hostapis()
                       if api["name"] == "Windows WASAPI" and api["default_input_device"] >= 0),
                      None)
    queued = Queue(maxsize=32)
    dropped = Event()

    def arrived(data, _frames, _times, status):
        if status.input_overflow:
            dropped.set()
        try:
            queued.put_nowait(bytes(data))
        except Full:
            dropped.set()

    try:
        rate = round(sd.query_devices(device, "input")["default_samplerate"])
        with sd.RawInputStream(device=device, channels=1, dtype="int16",
                               samplerate=rate, callback=arrived):
            def blocks():
                last = time.monotonic()
                while True:
                    if dropped.is_set():
                        raise RuntimeError("microphone input overflowed")
                    try:
                        data = queued.get(timeout=0.1)
                    except Empty:
                        if time.monotonic() - last > 2:
                            raise RuntimeError("microphone stopped delivering samples")
                        yield b""
                        continue
                    last = time.monotonic()
                    yield data
            yield rate, blocks()
    except sd.PortAudioError as error:
        raise RuntimeError(f"microphone {source}: {error}") from error


@contextmanager
def wav_input(path):
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        if (wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) != (1, 2, "NONE"):
            raise ValueError("expected a mono 16-bit PCM WAV")
        if not 8000 <= rate <= 192000 or wav.getnframes() > rate * LIMIT:
            raise ValueError("unsupported WAV sample rate or duration")
        yield rate, iter(lambda: wav.readframes(int(rate * SLICE)), b"")


def run_handy(executable, audio, rate):
    if rate != 16000:
        # Handy's headless input is 16 kHz mono. The Windows runtime is Python 3.12.
        import audioop
        audio, _ = audioop.ratecv(audio, 2, 1, rate, 16000, None)
    with tempfile.TemporaryDirectory(prefix="vox-handy-") as directory:
        path = Path(directory) / "speech.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            wav.writeframes(audio)
        result = subprocess.run([executable, "--transcribe-file", str(path), "--json"],
                                stdout=subprocess.PIPE, check=True, timeout=60)
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict) or not isinstance(text := payload.get("text"), str):
        raise ValueError("Handy did not return a transcript")
    return text.strip()


class Dictation:
    def __init__(self, model, handy=None):
        self.recognizer = Kroko(model)
        self.handy = handy

    def capture(self, source, decision, display):
        self.recognizer.reset()
        audio = bytearray() if self.handy else None
        partial = ""
        length = 0
        outcome = None
        started = time.monotonic()
        display.show("Listening")
        with source as (rate, blocks):
            self.recognizer.sample_rate = rate
            while True:
                outcome = decision()
                if outcome is not None:
                    break
                block = next(blocks, None)
                if block is None:
                    outcome = "up"
                    break
                if not block:
                    continue
                length += len(block)
                if length > rate * 2 * LIMIT or time.monotonic() - started > LIMIT:
                    raise TimeoutError("recording exceeded five minutes")
                if audio is not None:
                    audio.extend(block)
                if text := self.recognizer.feed(block):
                    partial = text
                    display.show("Preview", partial)
        if outcome != "up" or length < rate // 5:
            display.show("Cleared")
            return None
        display.show("Processing", partial)
        text = (run_handy(self.handy, audio, rate) if self.handy
                else (self.recognizer.feed(None) or partial))
        if text:
            display.show("Draft", text)
        return text


def controller_lines(fd, output):
    pending = bytearray()
    try:
        while chunk := os.read(fd, 4096):
            pending.extend(chunk)
            while (newline := pending.find(b"\n")) >= 0:
                output.put(bytes(pending[:newline]))
                del pending[:newline + 1]
                if newline > 4096:
                    return
            if len(pending) > 4096:
                output.put(bytes(pending))
                return
    except OSError as error:
        output.put(error)
    finally:
        output.put(None)


def controller_event(line):
    if isinstance(line, OSError):
        raise line
    if len(line) > 4096:
        raise ValueError("controller event exceeds 4096 bytes")
    event = json.loads(line)
    if (not isinstance(event, dict) or set(event) != {"event", "id", "source"}
            or event["event"] not in ("down", "up", "cancel") or type(event["id"]) is not int
            or not isinstance(event["source"], str) or not event["source"].strip()
            or any(not char.isprintable() for char in event["source"])):
        raise ValueError("expected a down, up or cancel event with an id and microphone source")
    return event


def push_to_talk(voice, display_enabled, stdin, capture_source=microphone):
    events = Queue(maxsize=32)
    Thread(target=controller_lines, args=(stdin, events), daemon=True).start()
    while (line := events.get()) is not None:
        ended = False
        try:
            event = controller_event(line)
            if event["event"] != "down":
                raise ValueError("expected a press event")

            def decision():
                nonlocal ended
                while True:
                    try:
                        release = events.get_nowait()
                    except Empty:
                        return None
                    if release is None:
                        ended = True
                        return "cancel"
                    release = controller_event(release)
                    if release == event:
                        continue
                    if release == dict(event, event="up"):
                        return "up"
                    if release != dict(event, event="cancel"):
                        notice("mismatched release; take discarded")
                    return "cancel"

            display = Display(display_enabled)
            try:
                text = voice.capture(capture_source(event["source"]), decision, display)
                if text:
                    print(text, flush=True)
            finally:
                display.close()
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
            notice(f"take discarded: {error}")
        if ended:
            return


def console_decision(seconds):
    if seconds is not None:
        def timed():
            nonlocal deadline
            now = time.monotonic()
            if deadline is None:
                deadline = now + seconds
            return "up" if now >= deadline else None

        deadline = None
        return timed
    if sys.platform != "win32":
        raise ValueError("use --seconds for standalone recording on Linux")
    import msvcrt
    if not sys.stdin.isatty():
        raise ValueError("use --seconds outside an interactive terminal")
    notice("press Enter to finish or Esc to discard")

    def pressed():
        if msvcrt.kbhit():
            key = msvcrt.getwch()
            if key == "\r":
                return "up"
            if key == "\x1b":
                return "cancel"
        return None
    return pressed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", choices=models.PREVIEW, default="fr")
    parser.add_argument("--models", type=Path)
    parser.add_argument("--no-ribbon", action="store_true")
    parser.add_argument("--pulse-root", type=Path, help="optional extracted PulseAudio tools on Linux")
    parser.add_argument("--handy", metavar="HANDY.EXE",
                        help="use this installed native Handy for the final pass instead of Kroko")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("devices", help="list native audio endpoints and device indexes")
    commands.add_parser("download-model", help="download and verify the selected Kroko model")
    commands.add_parser("ptt", help="record between matching JSON press and release events on stdin")
    record = commands.add_parser("record", help="record locally; use Enter to finish or Esc to cancel")
    record.add_argument("--source", default="default", help="Windows audio device name or index")
    record.add_argument("--seconds", type=float)
    transcribe = commands.add_parser("transcribe", help="run live and final recognition on a local WAV")
    transcribe.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if sys.platform not in ("win32", "linux"):
        parser.error("the recorder supports Windows, Linux and WSL")
    windows = sys.platform == "win32"
    capture_source = microphone if windows else partial(pulse_capture.microphone, root=args.pulse_root)
    if args.action == "devices":
        if windows:
            import sounddevice as sd
            print(sd.query_devices())
        else:
            print(pulse_capture.query(args.pulse_root, "list", "short", "sources"), end="")
        return 0
    root = args.models or (Path(os.environ["LOCALAPPDATA"]) / "Vox/models" if windows
                           else Path.home() / ".local/state/vox/copilot-runtime/models")
    if args.action == "download-model":
        models.preview(root, args.lang)
        return 0
    handy = shutil.which(args.handy) if args.handy else None
    if args.handy and (not handy or (windows and Path(handy).suffix.lower() != ".exe")):
        parser.error("--handy must point to an installed Handy executable")
    if args.action == "record" and args.seconds is not None and not 0.1 <= args.seconds < LIMIT:
        parser.error("--seconds must be at least 0.1 and less than 300")
    voice = Dictation(root / f"kroko-{args.lang}", handy)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.action == "ptt":
        push_to_talk(voice, not args.no_ribbon, sys.stdin.fileno(), capture_source)
        return 0
    display = Display(not args.no_ribbon)
    try:
        if args.action == "record":
            text = voice.capture(capture_source(args.source), console_decision(args.seconds), display)
        else:
            text = voice.capture(wav_input(args.file), lambda: None, display)
        if text:
            print(text, flush=True)
    finally:
        display.close()
    return 0


def cli():
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (ImportError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        notice(error)
        sys.exit(1)


if __name__ == "__main__":
    cli()
