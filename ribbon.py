"""Select a ribbon renderer and send plain display snapshots over stdin."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Condition, Thread


def plain(text, limit):
    return "".join(char for char in " ".join(text.split()) if char.isprintable())[:limit]


def frame(mode, label, text):
    return (json.dumps({"mode": plain(mode, 24), "label": plain(label, 128),
                        "text": plain(text, 768)}, ensure_ascii=False) + "\n").encode()


def windows_host(root):
    if sys.platform != "linux":
        return None
    try:
        release = Path("/proc/sys/kernel/osrelease").read_text()
    except FileNotFoundError:
        return None
    if "microsoft" not in release.lower():
        return None
    launcher = shutil.which("py.exe") or "/mnt/c/Windows/py.exe"
    script = root / "ribbon-windows.py"
    if not os.access(launcher, os.X_OK) or not script.is_file():
        return None
    try:
        path = subprocess.check_output(["wslpath", "-w", script], text=True, timeout=2).rstrip("\r\n")
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Vox ribbon: cannot translate the Windows renderer path: {error}", file=sys.stderr)
        return None
    return [launcher, "-3", path]


def selection(root):
    value = os.environ.get("VOX_RIBBON", "auto")
    if sys.platform == "win32" and value in ("auto", "local"):
        return [sys.executable, str(root / "ribbon-windows.py")], False
    if value == "auto":
        return windows_host(root), True
    if value == "local":
        return None, False
    try:
        command = json.loads(value)
    except json.JSONDecodeError:
        command = None
    if (not isinstance(command, list) or not command or not command[0]
            or not all(isinstance(arg, str) and "\0" not in arg for arg in command)):
        raise ValueError("VOX_RIBBON must be auto, local, or a JSON argument array")
    return command, False


class ExternalRibbon:
    def __init__(self, command):
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                      creationflags=flags)
        self.changed = Condition()
        self.last = self.pending = self.error = None
        self.closed = False
        self.writer = Thread(target=self.write, daemon=True)
        self.writer.start()

    def write(self):
        try:
            with self.child.stdin as pipe:
                while True:
                    with self.changed:
                        self.changed.wait_for(lambda: self.closed or self.pending is not None)
                        if self.pending is None:
                            return
                        data, self.pending = self.pending, None
                    pipe.write(data)
                    pipe.flush()
        except OSError as error:
            with self.changed:
                self.error = error

    def paint(self, mode, label, text):
        data = frame(mode, label, text)
        with self.changed:
            if self.error is not None:
                raise self.error
            if (code := self.child.poll()) is not None:
                raise OSError(f"renderer exited with status {code}")
            if not self.closed and data != self.last:
                self.last = self.pending = data
                self.changed.notify()

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify()
        try:
            self.child.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            self.child.terminate()
            try:
                self.child.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        self.writer.join(timeout=0.5)
