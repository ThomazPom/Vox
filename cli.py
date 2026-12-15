#!/usr/bin/python3 -I
"""Run Vox commands after the launcher has filtered keyboard repeat."""

import argparse
import os
from pathlib import Path
import runpy
import sys

root = Path.home() / ".local/state/vox"
parser = argparse.ArgumentParser(prog="vox", description=__doc__)
commands = parser.add_subparsers(dest="action", required=True)
bind = commands.add_parser("bind", help="Verify and save a Codex target")
bind.add_argument("directory")
bind.add_argument("thread")
bind.add_argument("socket", nargs="?")
commands.add_parser("check", help="Check the configured thread without sending")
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
args = parser.parse_args()
if args.action in ("bind", "check"):
    os.execv(root / "send", ["send", "--target", *sys.argv[1:]])
elif args.action == "shortcut":
    if args.test and not args.portal:
        parser.error("--test requires --portal")
    runpy.run_path(str(root / "shortcut.py"))["main"](args.portal, args.test)
elif args.action == "ptt":
    runpy.run_path(str(root / "ptt.py"))["main"](args.send)
elif args.action == "transcribe":
    audio = sys.stdin.buffer.read(9600001)
    if not audio or len(audio) > 9600000 or len(audio) % 2:
        parser.error("Expected up to five minutes of mono 16 kHz s16le PCM")
    print(runpy.run_path(str(root / "stream"))["transcribe"](audio))
else:
    if args.action == "key" and args.physical:
        os.execv(root / "key", ["key", "--physical", args.physical])
    os.execv(root / args.action, sys.argv[1:])
