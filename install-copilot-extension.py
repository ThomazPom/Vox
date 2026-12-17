"""Install Vox for the current user's Copilot CLI, without a launcher or key hook."""

import argparse
import json
import os
from pathlib import Path
import shutil
from shlex import join
import struct
import subprocess
import sys
import tempfile

import models


ROOT = Path(__file__).resolve().parent
EXTENSION = ROOT / "integrations/copilot/vox"


def atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
    try:
        temp.write_bytes(content)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def read_settings(path):
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def write_settings(path, data):
    atomic(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())


def required(name):
    if path := shutil.which(name):
        return path
    raise ValueError(f"Missing {name}; install it before running this setup")


def windows_backend(lang, source):
    if sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise ValueError("Use native 64-bit Python 3.12: py -3.12 install-copilot-extension.py")
    root = Path(os.environ["LOCALAPPDATA"]) / "Vox"
    venv = root / "venv"
    python = venv / "Scripts/python.exe"
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    subprocess.run([python, "-m", "pip", "install", "--only-binary=:all:",
                    "-r", ROOT / "requirements-windows.txt"], check=True)
    models.preview(root / "models", lang)
    runtime = root / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    for name in ("vox-windows.py", "kroko.py", "models.py", "ribbon.py", "ribbon-windows.py"):
        atomic(runtime / name, (ROOT / name).read_bytes())
    return {
        "backend": [str(python), str(runtime / "vox-windows.py"), "--lang", lang, "ptt"],
        "source": source or "default",
        "python": [str(python)],
    }


def linux_backend(lang, source):
    required("parec")
    handy = shutil.which("handy") or Path.home() / ".local/bin/handy"
    if not os.access(handy, os.X_OK):
        raise ValueError("Install native Linux Handy with --transcribe-file first (see README)")
    python = Path("/usr/bin/python3")
    if not python.is_file():
        raise ValueError("Missing /usr/bin/python3; see the Linux prerequisites in the README")
    subprocess.run([python, "-I", "-c", "import gi, numpy, websockets"], check=True)
    if source is None:
        source = subprocess.check_output([required("pactl"), "get-default-source"], text=True).strip()
    if not source or source.endswith(".monitor"):
        raise ValueError("No default microphone found; use --source with an input device")
    subprocess.run([python, "-I", ROOT / "install.py", "--lang", lang],
                   stdin=subprocess.DEVNULL, check=True)
    return {
        "backend": [str(Path.home() / ".local/bin/vox"), "ptt"],
        "source": source,
        "python": [str(python)],
    }


def inspect_extension(target):
    if not target.exists():
        return
    if (target.is_symlink() or not (target / "extension.mjs").is_file()
            or (target / "extension.mjs").read_bytes() != (EXTENSION / "extension.mjs").read_bytes()):
        raise ValueError(f"Refusing to overwrite an unrecognized extension at {target}")


def configure(home, backend):
    settings = home / "settings.json"
    config = read_settings(settings)
    target = home / "extensions/vox"
    command = (f'py.exe -3.12 "{target / "caption.py"}"' if os.name == "nt"
               else join([*backend["python"], str(target / "caption.py")]))
    footer = config.get("statusLine") or {}
    previous = footer.get("command", "") if isinstance(footer, dict) else ""
    if not footer or previous == command or any(
        name in previous for name in ("copilot-footer.py", "copilot_footer.py", str(target / "caption.py"))
    ):
        config["statusLine"] = {**footer, "command": command, "refreshInterval": 1}
    else:
        backend["display"] = "desktop"
        print("Kept the existing Copilot footer; Vox will use the desktop ribbon.")
    inspect_extension(target)
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in ("extension.json", "extension.mjs", "controller.mjs", "caption.py"):
        atomic(target / name, (EXTENSION / name).read_bytes())
    write_settings(target / "config.json", backend)
    config["experimental"] = True
    if read_settings(settings) != config:
        write_settings(settings, config)
    print(f"Installed Vox in {target}. Restart normal Copilot and run /vox start.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", choices=models.PREVIEW, default="fr")
    parser.add_argument("--source", help="Microphone name or index; defaults to the current input")
    args = parser.parse_args()
    if sys.platform not in ("win32", "linux"):
        parser.error("this installer supports Windows, Linux and WSL")
    home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot").resolve()
    inspect_extension(home / "extensions/vox")
    read_settings(home / "settings.json")
    backend = (windows_backend if sys.platform == "win32" else linux_backend)(args.lang, args.source)
    configure(home, backend)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Vox setup: {error}")
