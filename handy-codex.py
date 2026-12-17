#!/usr/bin/env -S -u LD_LIBRARY_PATH -u LD_PRELOAD /usr/bin/python3 -I
"""Send text to a verified Codex thread, including active turns."""


import fcntl
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import uuid


class Rejected(Exception):
    """Explicit server rejection, not a transport timeout."""


STATE = Path.home() / ".local/state/vox"
TARGET = STATE / "target.json"
DEFAULT_SOCKET = Path.home() / ".codex/app-server-control/app-server-control.sock"


def target(cwd, tid, socket=DEFAULT_SOCKET):
    if not all(Path(p).is_absolute() and ".." not in Path(p).parts for p in (cwd, socket)):
        raise ValueError("Absolute paths required")
    return dict(cwd=str(Path(cwd)), tid=str(uuid.UUID(tid)), socket=str(socket))


def inspect_thread(rpc, tid, cwd):
    thread = rpc("thread/read", threadId=tid, includeTurns=False)["thread"]
    if thread["id"] != tid or thread["cwd"] != cwd:
        raise ValueError("Unexpected target")
    status = thread["status"]["type"]
    if status not in ("idle", "active") or thread.get("canAcceptDirectInput") is False:
        raise ValueError("Thread unavailable")
    return status


def deliver(rpc, tid, text, cwd):
    message = dict(threadId=tid, clientUserMessageId=str(uuid.uuid4()),
                   input=[{"type": "text", "text": text}])
    for attempt in range(2):
        status = inspect_thread(rpc, tid, cwd)
        if status == "idle":
            result = rpc("turn/start", **message)
            if result["turn"]["status"] not in ("inProgress", "completed"):
                raise ValueError("Turn rejected")
            return "Message sent."

        turns = rpc("thread/turns/list", threadId=tid, limit=1, sortDirection="desc",
                    itemsView="notLoaded")["data"]
        if not turns or turns[0]["status"] != "inProgress":
            continue
        current = turns[0]["id"]
        try:
            result = rpc("turn/steer", expectedTurnId=current, **message)
        except Rejected as exc:
            if attempt or exc.args[0] != -32600 or not exc.args[1].startswith(
                    ("no active turn to steer", "expected active turn id ")):
                raise
            continue
        if result["turnId"] != current:
            raise ValueError("Turn not confirmed")
        return "Message added to the active turn."
    raise ValueError("No confirmed active turn")


def connect(*, cwd, tid, socket, text=None):
    from websockets.sync.client import unix_connect

    with unix_connect(str(socket), open_timeout=3, close_timeout=1, max_size=32 << 20) as ws:
        def rpc(method, **params):
            key = str(uuid.uuid4())
            ws.send(json.dumps(dict(id=key, method=method, params=params)))
            deadline = time.monotonic() + 8
            while True:
                msg = json.loads(ws.recv(timeout=max(0, deadline - time.monotonic())))
                if msg.get("id") == key:
                    if "error" in msg:
                        raise Rejected(msg["error"]["code"], msg["error"]["message"])
                    return msg["result"]

        rpc("initialize", clientInfo={"name": "vox_dictation", "version": "1"},
            capabilities={"experimentalApi": True})
        ws.send('{"method":"initialized"}')
        if text is None:
            return inspect_thread(rpc, tid, cwd)
        return deliver(rpc, tid, text, cwd)


def read_target(path=None):
    return target(**json.loads((path or TARGET).read_text()))


def run_resolver(path, *args):
    if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022:
        raise ValueError("Unsafe resolver")
    return subprocess.check_output([path, *args], timeout=5, stderr=subprocess.DEVNULL)


def default_target():
    ui = runpy.run_path(str(Path(__file__).with_name("codex_ui.py")))
    config = ui["settings"]()
    if config["target"] in ("codex", "terminal"):
        query = {"action": "select"}
        if config["target"] == "terminal":
            focus = runpy.run_path(str(Path(__file__).with_name("terminal_focus.py")))
            query["prefix"] = focus["focused_prefix"]()
        displayed = ui["request"](query)
        if "prefix" in query and not displayed["tid"].startswith(query["prefix"]):
            raise ValueError("The bridge returned a different thread.")
        route = config.get("socket_resolver")
        socket = config["socket"] or DEFAULT_SOCKET
        if route:
            socket = os.fsdecode(run_resolver(Path(route), displayed["tid"], displayed["cwd"])).rstrip("\n")
        return target(**displayed, socket=socket)

    resolver = Path.home() / ".config/vox/resolve"
    if resolver.exists():
        return target(**json.loads(run_resolver(resolver)))
    return read_target()


def select(session):
    if os.environ.get("VOX_HERE"):
        config = target(**json.loads(os.environ["VOX_HERE"]))
        label = "Here"
    else:
        config = default_target()
        label = "Codex"
    connect(**config)
    save_target(config, session / "target.json")
    return label


def current():
    if os.environ.get("VOX_LIVE") == "1":
        return read_target(Path(os.environ["RUNTIME_DIRECTORY"]) / "target.json")
    return default_target()


def save_target(config, path=None):
    path = path or TARGET
    directory = path.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ValueError("Directory is not private")
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
        try:
            json.dump(config, out)
            out.close()
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def bind(config):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    with (runtime / "vox-press").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (runtime / "vox-stream").exists():
            raise RuntimeError("Recording in progress")
        connect(**config)
        save_target(config)


def configure(args):
    if args == ["check"]:
        print("Verified target:", connect(**current()))
    elif len(args) in (3, 4) and args[0] == "bind":
        bind(target(*args[1:]))
        print("Target verified and saved.")
    else:
        raise SystemExit("Usage: send --target check | --target bind DIRECTORY UUID [SOCKET]")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--target":
        try:
            configure(sys.argv[2:])
        except Exception:
            sys.exit("Check the thread, folder and socket. End dictation before changing targets.")
        sys.exit(0)
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        sys.exit(1)
    try:
        message = connect(**current(), text=sys.stdin.read() if sys.argv[1] == "--stdin" else sys.argv[1])
    except Exception:
        message = None
    if message and os.environ.get("VOX_LIVE") == "1":
        sys.exit(0)
    try:
        subprocess.run(["/usr/bin/notify-send", "--transient", "-t", "2200", "Handy",
                        message or "Delivery not confirmed. Check the Codex thread."],
                       timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass
    sys.exit(0 if message else 1)
