#!/usr/bin/python3 -I
"""Detect speech and send commands without closing the microphone."""


from collections import deque
from concurrent.futures import ThreadPoolExecutor
import fcntl
from itertools import count
import json
import os
from pathlib import Path
import re
import runpy
import socket
import shutil
import subprocess as sp
import sys
import tempfile
import time
import wave


ROOT = Path(__file__).resolve().parent
TURBO = __name__ == "__main__" and sys.argv[2:] == ["--turbo"]

RATE = 16000
FRAME = 512 * 2
PAUSE = 13
WAIT = 4 * RATE * 2 // FRAME
PREVIEW_CHARS = 1024
WINDOW = 300 * RATE * 2 // FRAME
# Command grammar is separate from the language of the speech model.
language = runpy.run_path(str(ROOT / "language.py"))
personal = __name__ == "__main__"
patterns = language["load"]()[2] if personal else {}
assistant = language["assistant"]() if personal else "Vox"


def pattern(name, default):
    expression = patterns.get(name, default)
    if name in ("DIRECT", "WAKE"):
        expression = expression.replace("vox", re.escape(assistant.lower()))
    return re.compile(expression, re.I)


NOISE = pattern("NOISE", r"[\[(](?:silence|noise|music|inaudible)[\])]")
DIRECT = pattern("DIRECT", r"\bsend[\s,.:;-]+now\b|\bthanks[\s,.:;-]+(?:vox|codex)\b"
                 r"|(?<![\w-])(?<!word )baby(?![\w-])")
WORD = re.compile(r"[^\W_]")
CLEAR = pattern("CLEAR", r"\W*clear\W*")
WAKE = pattern("WAKE", r"^[\W_]*(?:hey|hi|hello)[\s,.:;-]+(?:(?P<Codex>codex)|(?P<Vox>vox))\b[\W_]*")
HESITATION = pattern("HESITATION", r"(?:[\W_]*(?:m{2,}|hm+|oh*|hey|uh+|huh|yeah)\b)+[\W_]*")
END = pattern("END", r"(?<!\S)send\s*[.!?…]*\s*$")
COLON = pattern("COLON", r"(?<!\S)colon\s*[,.:;]?$")
NEGATIVE = pattern("NEGATIVE", r"\b(?:not|never|don't|cannot|avoid|nothing)$")
VERB_PREFIX = pattern("VERB_PREFIX", r"\b(?:to|will|can|may|should|must|might|would|could|already|please)$")


def clean_text(text):
    text = NOISE.sub(" ", text).strip()
    chunks = re.split(r"(?<=[.!?…])\s+", text)
    return " ".join(chunk for chunk in chunks if WORD.search(chunk)
                    and not HESITATION.fullmatch(chunk))


def command_text(text, isolated):
    match = END.search(text)
    if not match:
        return None
    body = text[:match.start()].rstrip()
    colon = COLON.search(body)
    if colon:
        body = body[:colon.start()].rstrip()
    elif not isolated and VERB_PREFIX.search(body):
        return None
    if not body or NEGATIVE.search(body.rstrip(" .,;:!?…")):
        return None
    return body.rstrip(" ,:;")


class Triggers:

    def __init__(self, emit, stats):
        self.emit = emit
        self.stats = stats
        self.sections = deque()
        self.delayed = None
        self.addressed = None
        stats.update(commands=0, directs=0, delayed=0, discarded=0, expired=0,
                     clears=0, calls=0)

    @property
    def draft(self):
        return " ".join(text for _, text in self.sections)

    def expire(self, frame):
        if not self.sections or frame - self.sections[0][0] <= WINDOW:
            return
        while self.sections and frame - self.sections[0][0] > WINDOW:
            self.sections.popleft()
            self.stats["expired"] += 1
        if self.delayed:
            body = command_text(self.draft, True)
            if self.addressed and not body:
                body = self.draft
            if body and WORD.search(body):
                self.delayed = (self.delayed[0], body)
            else:
                self.delayed = None
                self.addressed = None
                self.sections.clear()

    def send(self, body, mode):
        self.addressed = None
        if not WORD.search(body):
            return
        self.stats["commands"] += 1
        self.stats[mode] += 1
        self.emit(body)

    def recognize(self, text, last, isolated):
        text = clean_text(text)
        if not WORD.search(text):
            return
        if self.delayed and DIRECT.fullmatch(text.strip(" .,;:!?…")):
            body = self.delayed[1]
            self.delayed = None
            self.sections.clear()
            self.send(body, "directs")
            return
        wake = WAKE.match(text)
        clear = CLEAR.fullmatch(text)
        if self.delayed:
            if not self.addressed or wake or clear:
                self.stats["discarded"] += 1
            self.delayed = None
        if wake or clear:
            self.sections.clear()
            self.addressed = wake.lastgroup if wake else None
            if self.addressed == "Vox":
                self.addressed = assistant
            self.stats["calls"] += int(wake is not None)
            self.stats["clears"] += 1
            if not self.addressed and live:
                live.event("flash", "", "Cleared")
            text = text[wake.end():] if wake else ""
            if not WORD.search(text):
                if self.addressed:
                    self.delayed = (last + WAIT, "")
                return
        parts = DIRECT.split(text)
        for index, part in enumerate(parts[:-1]):
            if index:
                part = part.lstrip(" .,;:!?…")
            body = (self.draft + " " + part).strip(" \t\n,;:")
            self.send(body, "directs")
            self.sections.clear()
        tail = parts[-1].strip()
        if len(parts) > 1:
            tail = tail.lstrip(" .,;:!?…")
        if not WORD.search(tail):
            return
        self.sections.append((last, tail))
        body = command_text(self.draft, isolated)
        if self.addressed and not body:
            body = self.draft
        if body and WORD.search(body):
            self.delayed = (last + WAIT, body)
        else:
            self.stats["rejected_endings"] += 1

    def tick(self, frame, unverified):
        if not self.delayed:
            return
        deadline, body = self.delayed
        if frame >= deadline and (unverified is None or unverified >= deadline):
            self.delayed = None
            self.sections.clear()
            self.send(body, "delayed")


class Live:
    def __init__(self):
        self.ready = False
        self.last = None
        self.history = deque(maxlen=8)
        self.channel, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
        self.channel.setblocking(False)
        with peer:
            self.child = sp.Popen([sys.executable, "-I", ROOT / "live", str(peer.fileno())],
                                  pass_fds=(peer.fileno(),))

    def put(self, data):
        try:
            if not self.ready and self.child.poll() is None:
                try:
                    self.ready = self.channel.recv(16) == b"ready"
                except BlockingIOError:
                    pass
            self.channel.send(data)
            return True
        except BlockingIOError:
            return False
        except OSError:
            self.ready = False
            return False

    def event(self, mode, text="", suffix=""):
        if TURBO and mode not in ("flash", "reset"):
            suffix += " · Turbo"
        return self.put(json.dumps([mode, text, suffix]).encode())

    def update(self, block, frame, start, pending, triggers, failed):
        if self.child.poll() is not None:
            self.ready = False
            return
        if start == frame:
            self.event("reset")
            self.put(b"A" + b"".join(self.history) + block)
        elif start is not None:
            self.put(b"A" + block)
        self.history.append(block)
        if frame % 3:
            return
        tail = triggers.draft[-PREVIEW_CHARS:]
        if failed:
            view = ("Error", "Analysis unavailable · press the shortcut to finish", "")
        elif start is not None:
            view = ("Preview", tail, "")
        elif pending:
            view = ("Processing", tail, "")
        elif triggers.delayed:
            deadline, body = triggers.delayed
            seconds = max(0, deadline - frame) * FRAME / (RATE * 2)
            label = f" · {triggers.addressed}" if triggers.addressed else ""
            view = ("Sending" if body else "Listening", body[-PREVIEW_CHARS:], f"{label}  {seconds:.1f} s")
        else:
            view = ("Draft" if tail else "Listening", tail, "")
        if (not self.ready or self.last != view) and self.event(*view):
            self.last = view

    def close(self):
        self.channel.close()


live = None


def notice(message):
    sp.Popen(["notify-send", "--transient", "-t", "2600", "Voice dictation", message])


def detector():
    sys.path.insert(0, str(ROOT / "silero"))
    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.inter_op_num_threads = options.intra_op_num_threads = 1
    vad = ort.InferenceSession(str(ROOT / "silero" / "silero_vad_16k_op15.onnx"),
                               options, providers=["CPUExecutionProvider"])
    context = np.zeros((1, 64), dtype=np.float32)
    state = np.zeros((2, 1, 128), dtype=np.float32)
    rate = np.array(RATE, dtype=np.int64)
    streak = 0

    def speech(block):
        nonlocal state, streak
        samples = np.frombuffer(block, dtype="<i2").astype(np.float32) / 32768.0
        probability, state = vad.run(None, {
            "input": np.concatenate((context, samples[None, :]), axis=1),
            "state": state, "sr": rate,
        })
        context[0] = samples[-64:]
        streak = streak + 1 if probability.item() >= 0.5 else 0
        return streak >= 2

    return speech


def control(session, started, *, finish=False):
    with (session.parent / "vox-press").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            presses = [int(p) for p in (session / "presses").read_text().split()]
        except FileNotFoundError:
            presses = []
        if not presses:
            action = "record"
        elif any(b - a < 500_000_000 for a, b in zip([started] + presses, presses)):
            return "cancel"
        elif time.monotonic_ns() - presses[-1] < 500_000_000:
            return "pending"
        else:
            action = "manual"
        if finish:
            (session / "done").touch()
        return action


def capture(stream, speech, check, submit, emit, stats=None, *, display=None):
    if stats is None:
        stats = {}
    stats.update(analyses=0, resumptions=0, errors=0, rejected_endings=0, speech=False)
    triggers = Triggers(emit, stats)
    audio = bytearray()
    last = -1
    start = None
    pending = None
    failed = False
    pauses = deque()

    def first_unverified():
        if pending:
            return tested_start
        return pauses[0][0] if pauses else start

    for frame in count():
        triggers.expire(frame)
        if frame % 2 == 0:
            action = check()
            if action != "record":
                remaining = bool(pending or pauses or start is not None or failed)
                if stats.get("detector") == "unavailable":
                    remaining = True
                draft = triggers.draft
                if triggers.delayed and not remaining:
                    draft = triggers.delayed[1]
                return bytes(audio) if remaining else b"", action, draft
        block = stream.read(FRAME)
        if len(block) != FRAME:
            break
        audio.extend(block)
        if len(audio) > WINDOW * FRAME:
            del audio[:FRAME]
            if pending:
                boundary = max(0, boundary - FRAME)
            while pauses and frame - pauses[0][2] > WINDOW:
                pauses.popleft()
        if failed:
            if display:
                display(block, frame, None, None, triggers, True)
            continue
        if speech(block):
            stats["speech"] = True
            if start is None:
                start = frame
            last = frame
        elif start is not None and frame - last == PAUSE:
            pauses.append((start, frame + 1, last))
            start = None
        if display:
            display(block, frame, start, pending, triggers, False)

        if triggers.delayed and check() == "record":
            triggers.tick(frame, first_unverified())
        if pending and pending.done() and check() == "record":
            if tested != last:
                stats["resumptions"] += 1
            try:
                text = pending.result()
            except Exception:
                stats["errors"] += 1
                failed = True
                notice("Voice analysis failed. Press the shortcut to send.")
                continue
            if frame - tested <= WINDOW:
                isolated = bool(triggers.sections) and 4 <= tested - tested_start <= 47
                triggers.recognize(text, tested, isolated)
            del audio[:boundary]
            pending = None
            if triggers.delayed and check() == "record":
                triggers.tick(frame, first_unverified())
        if not pending and pauses:
            tested_start, end, tested = pauses.popleft()
            boundary = len(audio) - (frame + 1 - end) * FRAME
            stats["analyses"] += 1
            pending = submit(bytes(audio[:boundary]))
        if (not pending and start is None and len(audio) > FRAME * 10
                and stats.get("detector") != "unavailable"):
            del audio[:-FRAME * 10]
    return b"", "timeout", ""


def transcribe(audio):
    with tempfile.TemporaryDirectory(dir=os.getenv("RUNTIME_DIRECTORY") or os.environ["XDG_RUNTIME_DIR"]) as tmp:
        path = Path(tmp) / "speech.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, RATE, 0, "NONE", "NONE"))
            wav.writeframes(audio)
        command = [shutil.which("handy") or Path.home() / ".local/bin/handy", "--transcribe-file", path, "--json"]
        if TURBO:
            command.extend(["--model", "turbo"])
        else:
            command.extend(["--model", "handy-computer/parakeet-tdt-0.6b-v3-gguf/"
                            "parakeet-tdt-0.6b-v3-Q8_0.gguf"])
        result = sp.run(command, stdout=sp.PIPE, stderr=sp.DEVNULL, check=True, timeout=40)
        data = json.loads(result.stdout)
        if TURBO and data["model"] != "turbo":
            raise RuntimeError("Unexpected model")
        return data["text"].strip()


def tone(edge):
    sound = ROOT / ("tone_" + edge + ".wav")
    if sound.exists():
        sp.Popen(["paplay", sound])


def record(session, started, stats):
    try:
        speech = detector()
        stats["detector"] = "silero"
    except Exception:
        stats["detector"] = "unavailable"
        notice("Speech detection unavailable. Press the shortcut to send.")
        speech = lambda block: False

    def check():
        return control(session, started)

    deliveries = {}

    def collect(wait=False):
        for process, excerpt in list(deliveries.items()):
            if wait or process.poll() is not None:
                ok = process.wait() == 0
                stats["confirmed"] = stats.get("confirmed", 0) + int(ok)
                if live:
                    live.event("flash", excerpt, "Sent" if ok else "Error")
                del deliveries[process]

    def emit(body):
        collect()
        env = dict(os.environ, VOX_LIVE="1")
        process = sp.Popen([ROOT / "send", "--stdin"], stdin=sp.PIPE, env=env)
        process.stdin.write(body.encode())
        process.stdin.close()
        deliveries[process] = body[-PREVIEW_CHARS:]

    def display(block, frame, start, pending, triggers, failed):
        if deliveries and frame % 3 == 0:
            collect()
        if live:
            live.update(block, frame, start, pending, triggers, failed)
        if not stats.get("no_ribbon") and (not live or live.child.poll() is not None):
            stats["no_ribbon"] = True
            notice("Ribbon unavailable · press the shortcut to stop recording")

    if check() != "record":
        return
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sp.Popen(["/usr/bin/parec", "--raw", "--format=s16le", "--channels=1",
                       "--rate=16000", "--latency-msec=50"], stdout=sp.PIPE) as mic:
            try:
                if not mic.stdout.peek(1):
                    raise RuntimeError("Microphone unavailable")
                tone("start")
                if live:
                    live.event("Listening")
                audio, action, draft = capture(mic.stdout, speech, check,
                                               lambda data: pool.submit(transcribe, data), emit, stats,
                                               display=display)
                stats["stop"] = "key" if action in ("pending", "manual") else action
            finally:
                mic.terminate()
                if live:
                    live.close()
        tone("stop")
        collect(wait=True)
        if stats["commands"]:
            stats["accepted"] = stats["confirmed"] == stats["commands"]
    while check() == "pending":
        time.sleep(0.02)
    if check() == "cancel":
        stats["stop"] = "cancelled"
        return
    if not draft and len(audio) < RATE // 2:
        return
    tail = clean_text(transcribe(audio)) if audio else ""
    wake = WAKE.match(tail)
    if wake or CLEAR.fullmatch(tail):
        stats["clears"] += 1
        draft = ""
        tail = tail[wake.end():] if wake else ""
        if not WORD.search(tail):
            return
    text = (draft + " " + tail).strip()
    if not text:
        notice("No speech recognized.")
        return
    while (decision := control(session, started, finish=True)) == "pending":
        time.sleep(0.02)
    if decision == "cancel":
        stats["stop"] = "cancelled"
        return
    manual = sp.run([ROOT / "send", "--stdin"], input=text.encode(), env=dict(os.environ, VOX_LIVE="1"),
                    check=False).returncode == 0
    stats["accepted"] = manual and stats.get("accepted", True)


def report(session, stats):
    try:
        with tempfile.NamedTemporaryFile(dir=session, mode="w", delete=False) as out:
            json.dump(stats, out)
        os.replace(out.name, session.with_suffix(".json"))
    except OSError:
        pass


if __name__ == "__main__":
    session = Path(os.environ["RUNTIME_DIRECTORY"])
    stats = {"model": "turbo" if TURBO else "handy"}
    try:
        try:
            os.environ["VOX_DEST"] = runpy.run_path(str(ROOT / "send"))["select"](session)
        except Exception:
            stats["missing_target"] = True
            notice("Ambiguous or unavailable thread. Run vox check. Microphone closed.")
            sys.exit(1)
        if (ROOT / "live").exists():
            try:
                live = Live()
            except OSError:
                pass
        record(session, int(sys.argv[1]), stats)
    except Exception:
        stats["incident"] = True
        notice("Dictation failed. Check the thread before retrying.")
        sys.exit(1)
    finally:
        report(session, stats)
