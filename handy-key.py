#!/usr/bin/python3 -I
"""Handle desktop shortcuts without listening to the keyboard event stream."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import runpy
import select
import subprocess as sp
import sys
import time

ROOT = Path(__file__).resolve().parent
RUNTIME = Path(os.environ["XDG_RUNTIME_DIR"])
NAME = "vox-stream"
KEYS = {"above-tab": 41, "scroll-lock": 70, "f13": 183}
HOLD = 500_000_000
LIMIT = 300_000_000_000


def pressed(device, code):
    # EVIOCGKEY: inspect the configured key bit, never read keystrokes.
    length = code // 8 + 1
    state = fcntl.ioctl(device, 0x80004518 | (length << 16), bytes(length))
    return bool(state[-1] & (1 << (code % 8)))


def keyboard(code):
    for path in Path("/dev/input/by-path").glob("*-event-kbd"):
        try:
            with path.open("rb", buffering=0) as device:
                if pressed(device, code):
                    return os.dup(device.fileno())
        except OSError:
            continue


def start(now, here, turbo):
    env = dict(os.environ, VOX_HERE="", VOX_SHORTCUT_PID=os.getenv("VOX_SHORTCUT_PID", ""))
    if here:
        if not env.get("CODEX_THREAD_ID"):
            raise SystemExit("Run --here from a local Codex thread.")
        env["VOX_HERE"] = json.dumps(dict(cwd=str(Path.cwd()), tid=env["CODEX_THREAD_ID"]))
    ribbon_env = ["--setenv=VOX_RIBBON"] if "VOX_RIBBON" in env else []
    sp.run(["systemd-run", "--user", "--collect", "--quiet", "--unit=" + NAME,
            "--setenv=VOX_HERE", "--setenv=VOX_SHORTCUT_PID", *ribbon_env,
            "--property=Type=exec", "--property=RuntimeDirectory=" + NAME,
            "--property=RuntimeDirectoryMode=0700", "--property=StandardOutput=null",
            "--property=StandardError=null", str(ROOT / "stream"), str(now),
            *(["--turbo"] if turbo else [])], check=True, env=env)


def signal_session(now, down=None):
    session = RUNTIME / NAME
    marker = session / f"held-{now}"
    with (RUNTIME / "vox-press").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not session.is_dir() or (session / "done").exists():
            return
        if down:
            marker.touch()
        with (session / "presses").open("a") as out:
            print(now, file=out)
    if down:
        try:
            while down() and time.monotonic_ns() - now < LIMIT:
                time.sleep(.012)
            elapsed = time.monotonic_ns() - now
            if elapsed >= LIMIT:
                marker.rename(session / f"cancel-{now}")
            elif elapsed >= HOLD:
                marker.rename(session / f"release-{now}")
            else:
                marker.unlink()
        except FileNotFoundError:
            return
        except OSError:
            if marker.exists():
                marker.rename(session / f"cancel-{now}")


def cold_capture(down, now):
    # Buffer the first syllable while deciding whether this is a hold.
    audio = bytearray()
    ribbon = None
    with ThreadPoolExecutor(max_workers=1) as pool:
        with sp.Popen(["parec", "--raw", "--format=s16le", "--rate=16000", "--channels=1",
                       "--latency-msec=30"], stdout=sp.PIPE) as mic:
            try:
                sender = runpy.run_path(str(ROOT / "send"))
                target = pool.submit(sender["default_target"])
                attached = False
                while down():
                    elapsed = time.monotonic_ns() - now
                    if elapsed >= LIMIT:
                        raise TimeoutError("Hold exceeded five minutes")
                    if not ribbon and elapsed >= HOLD:
                        voice = runpy.run_path(str(ROOT / "stream"))
                        ribbon = voice["Live"]()
                        ribbon.event("Preview")
                        if audio:
                            ribbon.put(b"A" + audio)
                    if ribbon and target.done() and not attached:
                        ribbon.target(target.result())
                        attached = True
                    if select.select([mic.stdout], [], [], .012)[0]:
                        block = os.read(mic.stdout.fileno(), 4096)
                        if not block:
                            raise OSError("Microphone disconnected")
                        audio.extend(block)
                        if ribbon:
                            ribbon.put(b"A" + block)
            except BaseException:
                if ribbon:
                    ribbon.close()
                raise
            finally:
                mic.terminate()
        if ribbon:
            return voice, sender, target.result(), ribbon, bytes(audio)


def deliver(take):
    voice, sender, target, ribbon, audio = take
    try:
        ribbon.event("Processing")
        text = voice["clean_text"](voice["transcribe"](audio)) if audio else ""
        if text:
            sender["connect"](**target, text=text)
            ribbon.event("flash", text[-1024:], "Sent")
            time.sleep(.5)
    finally:
        ribbon.close()


def gesture(now, down=None, *, here=False, turbo=False, inherited=False):
    """Handle a tap or a live hold supplied by any shortcut adapter.

    A source must raise OSError if the release can no longer be trusted.
    """
    path = RUNTIME / "vox-key"
    with (os.fdopen(9, "a") if inherited else path.open("a")) as lock:
        if inherited:
            os.set_inheritable(lock.fileno(), False)
            if not os.path.samestat(os.fstat(lock.fileno()), path.stat()):
                raise ValueError("Invalid shortcut lock")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        active = (RUNTIME / NAME).is_dir()
        if active and (here or turbo):
            raise SystemExit("Already recording")
        if down is None or not down():
            return signal_session(now) if active else start(now, here, turbo)
        if active:
            return signal_session(now, down)
        take = cold_capture(down, now)
        if not take:
            return start(now, here, turbo)
    deliver(take)


def press(physical=None, *, here=False, turbo=False, inherited=False):
    now = time.monotonic_ns()
    code = KEYS.get(physical)
    fd = keyboard(code) if code else None
    if fd is None:
        return gesture(now, here=here, turbo=turbo, inherited=inherited)
    with os.fdopen(fd, "rb", buffering=0) as device:
        return gesture(now, lambda: pressed(device, code), here=here, turbo=turbo, inherited=inherited)


if __name__ == "__main__":
    try:
        press(sys.argv[2] if sys.argv[1:2] == ["--physical"] else None,
              here="--here" in sys.argv, turbo="--turbo" in sys.argv, inherited="--locked" in sys.argv)
    except Exception:
        sp.run(["notify-send", "--transient", "-t", "2400", "Vox",
                "Shortcut interrupted. Check the microphone and target."])
        sys.exit(1)
