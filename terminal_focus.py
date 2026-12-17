"""Select the last focused Codex terminal without a desktop-specific API."""

import errno
import os
from pathlib import Path
import pty
import re
import select
import signal
import subprocess
import tempfile
import termios
import time
import tty

TITLE = 'tui.terminal_title=["thread-id","activity","thread-name","project-name"]'
# Codex may shorten a UUID to 29 characters followed by three dots.
ID = re.compile(rb"^([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{5})(?:\.\.\.|[0-9a-f]{7})(?: \| | |$)")
OSC = re.compile(rb"\x1b\][02];")
END = re.compile(rb"\x07|\x1b\\")


def runtime():
    return Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def focused_prefix():
    """Never select an older view if the foreground client is in a picker."""
    clients = []
    for marker in runtime().glob("vox-terminal.*/focus.pid"):
        try:
            pid = int(marker.read_text())
            if not (Path("/proc") / str(pid)).exists():
                continue
            stamp = int(marker.with_name("focus.tty").read_text())
        except FileNotFoundError:
            raise ValueError("Waiting for terminal focus events.") from None
        clients.append((stamp, marker.parent))
    latest = max((stamp for stamp, _ in clients), default=0)
    winners = [folder for stamp, folder in clients if stamp == latest]
    if latest <= 0 or len(winners) != 1:
        raise ValueError("Focus a Codex terminal launched by Vox.")
    prefix = (winners[0] / "prefix").read_text()
    if not ID.fullmatch((prefix + "...").encode()):
        raise ValueError("No current Codex thread.")
    return prefix


class Titles:
    """Strip the routing prefix from the displayed title, including split OSCs."""

    def __init__(self, directory):
        self.path = directory / "prefix"
        self.tail = b""
        self.last = None

    def feed(self, chunk):
        data, self.tail = self.tail + chunk, b""
        out = bytearray()
        while data:
            start = OSC.search(data)
            if not start:
                tail = re.search(rb"\x1b(?:\][02]?)?\Z", data)
                if tail:
                    self.tail, data = data[tail.start():], data[:tail.start()]
                out.extend(data)
                break
            out.extend(data[:start.start()])
            end = END.search(data, start.end())
            if not end:
                rest = data[start.start():]
                if len(rest) <= 4096:
                    self.tail = rest
                else:
                    out.extend(rest)
                break
            title = data[start.end():end.start()]
            match = ID.match(title)
            prefix = match[1] if match else b""
            if self.last != prefix:
                stage = self.path.with_suffix(".new")
                stage.write_bytes(prefix)
                stage.replace(self.path)
                self.last = prefix
            if match:
                title = title[match.end():] or b"Codex"
            out.extend(start[0] + title + end[0])
            data = data[end.end():]
        return bytes(out)


class TerminalFocus:
    """Only retain focus timestamps, never the input stream."""
    events = re.compile(rb"\x1b\[(?:200~|201~|I|O)")
    fragments = (b"\x1b", b"\x1b[", b"\x1b[2", b"\x1b[20", b"\x1b[200", b"\x1b[201")

    def __init__(self, directory):
        self.path = directory / "focus.tty"
        self.partial = b""
        self.pasting = False

    def feed(self, data):
        data = self.partial + data
        self.partial = next((p for p in self.fragments if data.endswith(p)), b"")
        for token in self.events.finditer(data):
            event = token[0][2:]
            if self.pasting:
                if event == b"201~":
                    self.pasting = False
            elif event == b"200~":
                self.pasting = True
            elif event == b"I" or (event == b"O" and not self.path.exists()):
                # FocusOut must not replace the last FocusIn.
                stage = self.path.with_suffix(".stamp")
                stage.write_text(str(time.monotonic_ns() if event == b"I" else 0))
                stage.replace(self.path)


def relay_terminal(child, master, titles, focus):
    """Drain output even while a large paste fills the PTY."""
    os.set_blocking(master, False)
    pending = b""
    while True:
        readers = [master] if pending else [master, 0]
        ready, writable, _ = select.select(readers, [master] if pending else [], [], .25)
        if not ready and child.poll() is not None:
            return
        if master in ready:
            try:
                data = os.read(master, 65536)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    return
                raise
            if not data:
                return
            buf = memoryview(titles.feed(data))
            while buf:
                buf = buf[os.write(1, buf):]
        if master in writable:
            pending = pending[os.write(master, pending):]
        if 0 in ready:
            pending = os.read(0, 4096)
            if not pending:
                return
            focus.feed(pending)


def run(cmd, directory):
    """Give the client a controlling terminal so /dev/tty sees the same events."""
    if not os.isatty(0) or not os.isatty(1):
        raise SystemExit("Run this command inside an interactive terminal.")
    titles = Titles(directory)
    focus = TerminalFocus(directory)
    saved = termios.tcgetattr(0)
    marker = directory / "focus.pid"
    marker.write_text(str(os.getpid()))
    master, slave = pty.openpty()
    termios.tcsetattr(slave, termios.TCSANOW, saved)
    def resize(*_):
        if master is not None:
            termios.tcsetwinsize(master, termios.tcgetwinsize(1))
    resize()
    previous = signal.signal(signal.SIGWINCH, resize)
    try:
        tty.setraw(0, termios.TCSANOW)
        # Use a real controlling PTY without Python pre-exec callbacks.
        with subprocess.Popen(["setsid", "--ctty", cmd[0], "-c", TITLE, *cmd[1:]],
                              stdin=slave, stdout=slave, stderr=slave) as child:
            os.close(slave)
            slave = None
            try:
                relay_terminal(child, master, titles, focus)
            finally:
                os.close(master)
                master = None
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
            return child.wait()
    finally:
        termios.tcsetattr(0, termios.TCSANOW, saved)
        signal.signal(signal.SIGWINCH, previous)
        focus.path.unlink(missing_ok=True)
        titles.path.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        if slave is not None:
            os.close(slave)
        if master is not None:
            os.close(master)



def launch(args):
    with tempfile.TemporaryDirectory(prefix="vox-terminal.", dir=runtime()) as directory:
        return run(["codex", *args], Path(directory))
