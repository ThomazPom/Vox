#!/usr/bin/python3 -I
"""Install for the current desktop user without modifying the speech engine."""

import argparse
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile

SRC = Path(__file__).resolve().parent
LANG = runpy.run_path(str(SRC / "language.py"))
CONFIG = LANG["CONFIG"]
STATE = Path.home() / ".local/state/vox"
BIN = Path.home() / ".local/bin"


def write(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(data)
        os.fchmod(handle.fileno(), mode)
    os.replace(handle.name, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", help="Spoken assistant name")
    parser.add_argument("--lang", choices=["auto", "en", "fr"])
    parser.add_argument("--pack", type=Path, help="Local French JSON language pack")
    parser.add_argument("--assets", type=Path, help="Directory containing trusted local models")
    parser.add_argument("--offline", action="store_true", help="Do not fetch missing models")
    args = parser.parse_args()
    if not os.access("/usr/bin/flock", os.X_OK):
        parser.error("Install util-linux for the keyboard repeat guard")
    for path in (CONFIG, STATE, BIN):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022:
            parser.error(f"Unsafe installation path: {path}")
    if args.pack:
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / "fr.json"
            shutil.copyfile(args.pack, candidate)
            LANG["load"]("fr", Path(tmp))
            write(CONFIG / "fr.json", candidate.read_bytes())
    original = LANG["assistant"]()
    previous = CONFIG / "language"
    default = previous.read_text().strip() if previous.exists() else "auto"
    if sys.stdin.isatty():
        args.name = args.name or input(f"Assistant name [{original}]: ").strip()
        args.lang = args.lang or input(f"Ribbon and commands (auto/en/fr) [{default}]: ").strip()
    name = LANG["assistant"](args.name or original)
    selected = args.lang or default
    active, _, _ = LANG["load"](selected)
    if args.assets:
        for folder in ("silero", "kroko", "sherpalib", "vosklib", "vosk-model-small-fr-0.22"):
            source = (args.assets / folder).resolve()
            dest = STATE / ("kroko-" + active if folder == "kroko" else folder)
            if source.is_dir() and source != dest.resolve():
                if dest.exists() or dest.is_symlink():
                    parser.error(f"Asset already exists: {dest}")
                dest.symlink_to(source)
    if not args.offline:
        runpy.run_path(str(SRC / "models.py"))["setup"](STATE, active)
    write(CONFIG / "assistant", name.encode())
    write(previous, selected.encode())
    for module, dest in [("codex", "send"), ("key", "key"), ("live", "live"),
                         ("stream", "stream"), ("mic", "mic")]:
        write(STATE / dest, (SRC / f"handy-{module}.py").read_bytes(), 0o700)
    for filename in ("language.py", "ptt.py", "shortcut.py", "cli.py", "codex_ui.py",
                     "kroko.py", "ribbon.py", "ribbon-windows.py"):
        write(STATE / filename, (SRC / filename).read_bytes())
    write(BIN / "vox", (SRC / "vox").read_bytes(), 0o700)
    print(f"Installed {BIN / 'vox'} | assistant: {name} | language: {active}")
    print("Run vox shortcut for desktop bindings. No shortcut was changed.")
    if not shutil.which("handy"):
        print("Install Handy with file transcription support before recording.")


if __name__ == "__main__":
    main()
