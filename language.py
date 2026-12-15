"""Choose a local ribbon and command language independently of the ASR model."""

import json
import os
import re
from pathlib import Path

CONFIG = Path.home() / ".config/vox"


def assistant(name=None, directory=CONFIG):
    if name is None:
        path = directory / "assistant"
        name = path.read_text().strip() if path.exists() else "Vox"
    if not 1 <= len(name) <= 32 or not re.fullmatch(r"[^\W_]+(?:[ -][^\W_]+)*", name):
        raise ValueError("Use letters, numbers, spaces or hyphens (1-32 characters)")
    return name


def load(choice=None, directory=CONFIG):
    if choice is None:
        path = directory / "language"
        choice = os.getenv("VOX_LANG") or (path.read_text().strip() if path.exists() else "auto")
    auto = choice == "auto"
    if auto:
        locale = next((os.environ[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG")
                       if os.environ.get(k)), "en")
        choice = "fr" if locale.lower().startswith("fr") else "en"
    if choice == "en":
        return "en", {}, {}
    if choice != "fr":
        raise ValueError("Choose auto, en or fr")
    path = directory / "fr.json"
    if auto and not path.exists():
        return "en", {}, {}
    if not path.is_file():
        raise ValueError("Install a French language pack in ~/.config/vox/fr.json")
    data = json.loads(path.read_text())
    return choice, data["labels"], data["patterns"]
