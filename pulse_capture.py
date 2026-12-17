"""Capture local Linux microphone PCM via PulseAudio without touching the desktop."""

from contextlib import contextmanager
import os
from pathlib import Path
import select
import shutil
import subprocess
import time


def command(name, root=None):
    env = dict(os.environ)
    if root is None:
        program = shutil.which(name)
    else:
        program = root / "usr/bin" / name
        libraries = list((root / "usr/lib").glob("*-linux-gnu"))
        paths = [str(path) for lib in libraries for path in (lib, lib / "pulseaudio")]
        if env.get("LD_LIBRARY_PATH"):
            paths.append(env["LD_LIBRARY_PATH"])
        env["LD_LIBRARY_PATH"] = os.pathsep.join(paths)
    if not program or not os.access(program, os.X_OK):
        raise OSError(f"{name} is missing; install pulseaudio-utils or supply --pulse-root")
    if not env.get("PULSE_SERVER") and Path("/mnt/wslg/PulseServer").is_socket():
        env["PULSE_SERVER"] = "unix:/mnt/wslg/PulseServer"
    return program, env


def query(root, *args):
    pactl, env = command("pactl", root)
    return subprocess.check_output([pactl, *args], env=env, text=True, timeout=5)


@contextmanager
def microphone(source, *, root=None):
    if source == "default":
        source = query(root, "get-default-source").strip()
    if not source or source.endswith(".monitor"):
        raise ValueError("select a microphone, not an output monitor")
    parec, env = command("parec", root)
    with subprocess.Popen([parec, "--device=" + source, "--property=node.dont-reconnect=true",
                           "--raw", "--format=s16le", "--rate=16000", "--channels=1",
                           "--latency-msec=30"], stdout=subprocess.PIPE, env=env) as process:
        def blocks():
            last = time.monotonic()
            while True:
                if not select.select([process.stdout], [], [], 0.1)[0]:
                    if time.monotonic() - last > 2:
                        raise RuntimeError("microphone stopped delivering samples")
                    yield b""
                    continue
                data = os.read(process.stdout.fileno(), 4096)
                if not data:
                    raise RuntimeError("microphone disconnected")
                last = time.monotonic()
                yield data
        try:
            yield 16000, blocks()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
