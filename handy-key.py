#!/usr/bin/python3 -I
"""Control a transient dictation session with one shortcut."""


import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parent
RUNTIME = Path(os.environ["XDG_RUNTIME_DIR"])
NAME = "vox-stream"


def press(*, turbo=False, here=False):
    now = time.monotonic_ns()
    session = RUNTIME / NAME
    with (RUNTIME / "vox-press").open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        if not session.exists():
            env = dict(os.environ, VOX_HERE="")
            if here:
                if not env.get("CODEX_THREAD_ID"):
                    raise SystemExit("Run --here from the selected local Codex thread.")
                env["VOX_HERE"] = json.dumps(dict(cwd=str(Path.cwd()), tid=env["CODEX_THREAD_ID"]))
            subprocess.run([
                "systemd-run", "--user", "--collect", "--quiet", "--unit=" + NAME,
                "--setenv=VOX_HERE",
                "--property=Type=exec", "--property=RuntimeDirectory=" + NAME,
                "--property=RuntimeDirectoryMode=0700",
                "--property=StandardOutput=null", "--property=StandardError=null",
                str(ROOT / "stream"), str(now), *(["--turbo"] if turbo else []),
            ], check=True, env=env)
            return
        if turbo or here:
            raise SystemExit("Already recording. No changes made.")
        try:
            if (session / "done").exists():
                return
            with (session / "presses").open("a") as out:
                print(now, file=out)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--turbo"], ["--here"]):
        raise SystemExit("Usage: vox key [--turbo | --here]")
    press(turbo="--turbo" in sys.argv, here="--here" in sys.argv)
