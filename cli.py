#!/usr/bin/python3 -I
"""Run Vox commands after the launcher has filtered keyboard repeat."""

import argparse
import os
from pathlib import Path
import runpy
import sys
import re
import tempfile
import time

root = Path.home() / ".local/state/vox"
parser = argparse.ArgumentParser(prog="vox", description=__doc__)
commands = parser.add_subparsers(dest="action", required=True)
bind = commands.add_parser("bind", help="Verify and save a Codex target")
bind.add_argument("directory")
bind.add_argument("thread")
bind.add_argument("socket", nargs="?")
commands.add_parser("check", help="Check the configured thread without sending")
codex = commands.add_parser("codex", help="Configure native Codex routing and captions")
codex.add_argument("arguments", nargs=argparse.REMAINDER)
message = commands.add_parser("message", help="Show a temporary ribbon message without recording")
message.add_argument("text")
message.add_argument("--source", default="Vox", help="Short label for the sender")
commands.add_parser("mic", help="Test the default microphone and play back locally")
commands.add_parser("transcribe", help="Transcribe mono 16 kHz s16le PCM from stdin locally")
shortcut = commands.add_parser("shortcut", help="Inspect desktop shortcuts or use the XDG portal")
shortcut.add_argument("--portal", action="store_true", help="Request a global shortcut and listen")
shortcut.add_argument("--test", action="store_true", help="Only print portal gestures, never record")
key = commands.add_parser("key", help="Toggle voice input")
group = key.add_mutually_exclusive_group()
group.add_argument("--physical", choices=["above-tab", "scroll-lock", "f13"],
                   help="Enable tap, double tap and push-to-talk on this key")
group.add_argument("--here", action="store_true")
group.add_argument("--turbo", action="store_true")
ptt = commands.add_parser("ptt", help="Read push-to-talk events from stdin")
ptt.add_argument("--send", action="store_true", help="Send to the thread selected at press time")
listen = commands.add_parser("listen", help="Continuous dictation controlled by stdin")
listen.add_argument("--source", required=True, help="Exact microphone source name")
listen.add_argument("--send", action="store_true", help="Allow delivery instead of local preview")
args = parser.parse_args()
if args.action in ("bind", "check"):
    os.execv(root / "send", ["send", "--target", *sys.argv[1:]])
elif args.action == "codex":
    runpy.run_path(str(root / "codex_ui.py"))["main"](args.arguments)
elif args.action == "message":
    if not 1 <= len(args.source.strip()) <= 32 or not 1 <= len(args.text.strip()) <= 512:
        parser.error("Use a source of 1-32 characters and a message of 1-512 characters")
    os.execv(root / "live", ["live", "--message", args.source, args.text])
elif args.action == "shortcut":
    if args.test and not args.portal:
        parser.error("--test requires --portal")
    runpy.run_path(str(root / "shortcut.py"))["main"](args.portal, args.test)
elif args.action == "ptt":
    runpy.run_path(str(root / "ptt.py"))["main"](args.send)
elif args.action == "listen":
    if (not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,200}", args.source)
            or args.source.endswith(".monitor")):
        parser.error("Expected a microphone source name")
    with tempfile.TemporaryDirectory(dir=os.environ["XDG_RUNTIME_DIR"]) as directory:
        os.environ["RUNTIME_DIRECTORY"] = directory
        sys.argv = ["stream", str(time.monotonic_ns()), "--source", args.source]
        if args.send:
            sys.argv.append("--send")
        runpy.run_path(str(root / "stream"), run_name="__main__")
elif args.action == "transcribe":
    audio = sys.stdin.buffer.read(9600001)
    if not audio or len(audio) > 9600000 or len(audio) % 2:
        parser.error("Expected up to five minutes of mono 16 kHz s16le PCM")
    print(runpy.run_path(str(root / "stream"))["transcribe"](audio))
else:
    if args.action == "key" and args.physical:
        os.execv(root / "key", ["key", "--physical", args.physical])
    os.execv(root / args.action, sys.argv[1:])
