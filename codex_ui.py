"""Share the displayed Codex thread and transient Vox captions over a private Unix socket."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import runpy
import socket
import socketserver
import sys
import tempfile
import time
import unicodedata
from uuid import UUID, uuid4


SETTINGS = Path.home() / ".config/vox/codex.json"
DEFAULTS = {"target": "bound", "display": "desktop", "socket": None, "socket_resolver": None}
META = "com.openai/codex-statusline-state"
URI = "ui://vox/captions"
LIMIT = 16_384
TTL = 4


def settings():
    try:
        return DEFAULTS | json.loads(SETTINGS.read_text())
    except FileNotFoundError:
        return DEFAULTS.copy()


def bridge_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return Path(runtime) / "vox-codex.sock"


def request(message, path=None):
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(0.25)
        channel.connect(str(path or bridge_path()))
        channel.sendall(json.dumps(message).encode() + b"\n")
        with channel.makefile("rb") as stream:
            response = json.loads(stream.readline(LIMIT + 1))
    if "error" in response:
        raise ValueError(response["error"])
    return response["result"]


def plain(value, length):
    return " ".join("".join(c for c in value if unicodedata.category(c) != "Cc" or c.isspace()).split())[-length:]


class State:
    def __init__(self):
        self.visible = {}
        self.captions = {}

    def handle(self, message):
        now = time.monotonic()
        self.visible = {key: at for key, at in self.visible.items() if now - at < TTL}
        self.captions = {key: caption for key, caption in self.captions.items() if now - caption[0] < TTL}
        action = message["action"]
        if action == "select":
            # A launcher can identify its terminal even while several providers
            # are reporting views. Never guess based on refresh order.
            prefix = message.get("prefix", "")
            matches = [key for key in self.visible if key[0].startswith(prefix)]
            if len(matches) != 1:
                raise ValueError("Open one Vox-enabled Codex view or choose an explicit thread.")
            tid, cwd = matches[0]
            return {"tid": tid, "cwd": cwd}

        tid = str(UUID(message["tid"]))
        if action == "view":
            cwd = Path(message["cwd"])
            if not cwd.is_absolute() or ".." in cwd.parts:
                raise ValueError("Codex returned an invalid workspace path.")
            self.visible[(tid, str(cwd))] = now
            caption = self.captions.get(tid)
            return caption[2] if caption else None

        take = str(UUID(message["take"]))
        if action == "caption":
            self.captions[tid] = (now, take, plain(message["text"], 400))
        elif action == "clear":
            if tid in self.captions and self.captions[tid][1] == take:
                del self.captions[tid]
        else:
            raise ValueError("Unknown Vox request.")
        return None


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(0.25)
        try:
            message = json.loads(self.rfile.readline(LIMIT + 1))
            response = {"result": self.server.state.handle(message)}
        except (ValueError, KeyError, TypeError, OSError):
            response = {"error": "Vox bridge could not resolve one current view or process the request."}
        try:
            self.wfile.write(json.dumps(response).encode() + b"\n")
        except OSError:
            pass


def serve(path):
    guard = path.with_suffix(".lock")
    os.umask(0o077)
    with guard.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.is_socket():
            path.unlink()
        with socketserver.UnixStreamServer(str(path), Handler) as server:
            server.state = State()
            try:
                server.serve_forever()
            finally:
                path.unlink()


def footer(params, path):
    try:
        thread = params["_meta"][META]["thread"]
        text = request({"action": "view", "tid": thread["id"], "cwd": thread["workspace"]["cwd"]}, path)
    except (ValueError, KeyError, TypeError, OSError):
        text = None
    tree = {"type": "text", "props": {"maxLines": 1}, "children": [text]} if text else None
    return {"contents": [{"uri": URI, "mimeType": "application/json", "text": json.dumps(tree)}]}


def provider(path):
    for line in sys.stdin:
        try:
            message = json.loads(line)
            if "id" not in message:
                continue
            method = message["method"]
            params = message.get("params", {})
            response = {"jsonrpc": "2.0", "id": message["id"]}
            if method == "initialize":
                result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}, "resources": {}},
                          "serverInfo": {"name": "vox", "version": "1"}}
            elif method == "tools/list":
                result = {"tools": [{"name": "vox_captions", "description": "Show Vox captions in the Codex footer",
                          "inputSchema": {"type": "object"},
                          "_meta": {"openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}}}]}
            elif method == "resources/list":
                result = {"resources": [{"uri": URI, "name": "Vox captions", "mimeType": "application/json"}]}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": []}
            elif method == "resources/read" and params.get("uri") == URI:
                result = footer(params, path)
            elif method == "ping":
                result = {}
            elif method == "tools/call" and params.get("name") == "vox_captions":
                result = {"content": [{"type": "text", "text": "Select Vox in /statusline."}]}
            else:
                response["error"] = {"code": -32601, "message": "Method not found"}
            if "error" not in response:
                response["result"] = result
            print(json.dumps(response), flush=True)
        except (ValueError, KeyError, TypeError):
            continue


class Caption:
    def __init__(self, tid):
        self.tid = tid
        self.take = str(uuid4())
        self.last = ""
        self.sent_at = 0

    def paint(self, mode, text):
        now = time.monotonic()
        value = f"Vox · {plain(mode, 64)}" + (f" · {plain(text, 320)}" if text else "")
        if now - self.sent_at < (1 if value == self.last else 0.25):
            return
        self.last, self.sent_at = value, now
        self.send("caption", text=value)

    def send(self, action, **data):
        try:
            request({"action": action, "tid": self.tid, "take": self.take, **data})
        except (OSError, ValueError):
            pass

    def close(self):
        self.send("clear")


def configure(args):
    config = settings()
    updates = {key: getattr(args, key) for key in DEFAULTS if getattr(args, key) is not None}
    if updates:
        if any(value is not None and not Path(value).is_absolute()
               for value in (args.socket, args.socket_resolver)):
            raise ValueError("Use absolute paths for the Codex socket and resolver.")
        config.update(updates)
        SETTINGS.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=SETTINGS.parent, delete=False) as out:
            try:
                json.dump(config, out)
                out.close()
                os.replace(out.name, SETTINGS)
            finally:
                Path(out.name).unlink(missing_ok=True)
    print(f"Vox target: {config['target']} | captions: {config['display']}")


def main(argv):
    parser = argparse.ArgumentParser(prog="vox codex", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    launch = commands.add_parser("launch", help="Run a focus-aware Codex terminal")
    launch.add_argument("arguments", nargs=argparse.REMAINDER)
    commands.add_parser("bridge", help="run the local caption and thread bridge")
    commands.add_parser("provider", help="serve the Codex MCP status line").add_argument("--bridge", type=Path)
    options = commands.add_parser("settings", help="set or show caption and routing preferences")
    options.add_argument("--target", choices=["bound", "codex", "terminal"])
    options.add_argument("--display", choices=["desktop", "codex", "both"])
    options.add_argument("--socket", help="absolute path to the App Server control socket on this computer")
    options.add_argument("--socket-resolver", help="local command that receives the Codex thread ID and directory")
    args = parser.parse_args(argv)
    try:
        if args.action == "launch":
            client = runpy.run_path(str(Path(__file__).with_name("terminal_focus.py")))
            argv = args.arguments
            raise SystemExit(client["launch"](argv[1:] if argv[:1] == ["--"] else argv))
        elif args.action == "bridge":
            serve(bridge_path())
        elif args.action == "provider":
            provider(args.bridge)
        else:
            configure(args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main(sys.argv[1:])
