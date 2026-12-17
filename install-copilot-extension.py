"""Install Vox for the current user's Copilot CLI, without a launcher or key hook."""

import argparse
import json
import os
from pathlib import Path
from shlex import join
import struct
import subprocess
import sys
import tempfile

import models
import pulse_capture


ROOT = Path(__file__).resolve().parent
EXTENSION = ROOT / "integrations/copilot/vox"
RECORDER = ("vox_recorder.py", "pulse_capture.py", "kroko.py", "models.py", "ribbon.py",
            "ribbon-windows.py")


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


def install_recorder(runtime, files):
    runtime.mkdir(parents=True, exist_ok=True)
    for name in (*RECORDER, *files):
        atomic(runtime / name, (ROOT / name).read_bytes())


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
    install_recorder(runtime, ("vox-windows.py",))
    return {
        "backend": [str(python), str(runtime / "vox-windows.py"), "--lang", lang, "ptt"],
        "source": source or "default",
        "python": [str(python)],
    }


def linux_backend(lang, source, pulse_root):
    pulse_capture.command("parec", pulse_root)
    if source is None:
        source = pulse_capture.query(pulse_root, "get-default-source").strip()
    if not source or source.endswith(".monitor"):
        raise ValueError("No default microphone found; use --source with an input device")
    root = Path.home() / ".local/state/vox/copilot-runtime"
    venv = root / "venv"
    python = venv / "bin/python"
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", venv], check=True)
    subprocess.run([python, "-m", "pip", "install", "--only-binary=:all:",
                    "-r", ROOT / "requirements-recorder.txt"], check=True)
    models.preview(root / "models", lang)
    install_recorder(root, ("handy-live.py", "codex_ui.py", "language.py"))
    pulse_options = ["--pulse-root", str(pulse_root)] if pulse_root is not None else []
    return {
        "backend": [str(python), str(root / "vox_recorder.py"), "--lang", lang, *pulse_options, "ptt"],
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
    parser.add_argument("--pulse-root", type=Path, help="Reuse extracted PulseAudio tools on Linux")
    args = parser.parse_args()
    if sys.platform not in ("win32", "linux"):
        parser.error("this installer supports Windows, Linux and WSL")
    if sys.platform == "win32" and args.pulse_root is not None:
        parser.error("--pulse-root is for Linux only")
    home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot").resolve()
    inspect_extension(home / "extensions/vox")
    read_settings(home / "settings.json")
    backend = (windows_backend(args.lang, args.source) if sys.platform == "win32" else
               linux_backend(args.lang, args.source, args.pulse_root.resolve() if args.pulse_root else None))
    configure(home, backend)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Vox setup: {error}")
