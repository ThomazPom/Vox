"""Publish a Vox ribbon snapshot to the Copilot session that owns it."""

import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import sys
import tempfile
from threading import Thread
import time


def directory():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "Vox" / "copilot-captions"
    return Path.home() / ".local/state/vox/copilot-captions"


def publish(path):
    updates = Queue(maxsize=32)

    def read():
        try:
            for line in sys.stdin.buffer:
                view = json.loads(line)
                label, text = view["label"], view["text"]
                updates.put(" | ".join(part for part in (label, text) if part))
        except (ValueError, KeyError, TypeError) as error:
            updates.put(error)
        finally:
            updates.put(None)

    Thread(target=read, daemon=True).start()
    value = ""
    try:
        while True:
            try:
                pending = updates.get(timeout=1)
            except Empty:
                pending = value
            if pending is None:
                return
            if isinstance(pending, Exception):
                raise pending
            value = pending
            if value:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                                 delete=False) as out:
                    temp = Path(out.name)
                    json.dump({"caption": value, "until": time.time() + 5}, out)
                try:
                    temp.replace(path)
                finally:
                    temp.unlink(missing_ok=True)
    finally:
        path.unlink(missing_ok=True)


def footer(payload):
    session = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(session, str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",
                                                        session, re.I):
        return ""
    try:
        value = json.loads((directory() / f"{session.lower()}.json").read_bytes())
    except (FileNotFoundError, json.JSONDecodeError):
        return ""
    if not isinstance(value, dict):
        return ""
    caption, until = value.get("caption"), value.get("until", 0)
    if isinstance(caption, str) and isinstance(until, (int, float)) and until > time.time():
        return "".join(char for char in caption if char.isprintable())[:140]
    return ""


if __name__ == "__main__":
    if sys.argv[1:] == ["write"]:
        publish(Path(os.environ["VOX_CAPTION_PATH"]))
    else:
        try:
            content = footer(json.load(sys.stdin))
        except json.JSONDecodeError:
            content = ""
        if content:
            sys.stdout.reconfigure(encoding="utf-8")
            print(content)
