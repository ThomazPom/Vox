import contextlib
from io import StringIO
import json
from pathlib import Path
import runpy
import tempfile
import unittest


setup = runpy.run_path(str(Path(__file__).with_name("install-copilot-extension.py")))


class ConfigureCopilot(unittest.TestCase):
    def test_existing_unrelated_footer_is_kept_and_vox_uses_desktop(self):
        with tempfile.TemporaryDirectory() as root, contextlib.redirect_stdout(StringIO()):
            home = Path(root)
            settings = home / "settings.json"
            previous = {"statusLine": {"command": "custom-status"}, "theme": "dark"}
            settings.write_text(json.dumps(previous), encoding="utf-8")
            backend = {"backend": ["vox", "ptt"], "source": "mic", "python": ["python3"]}
            setup["configure"](home, backend)
            self.assertEqual(json.loads(settings.read_bytes()), {**previous, "experimental": True})
            saved = home / "extensions/vox/config.json"
            self.assertEqual(json.loads(saved.read_bytes())["display"], "desktop")

    def test_foreign_extension_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            target = home / "extensions/vox"
            target.mkdir(parents=True)
            entry = target / "extension.mjs"
            entry.write_text("export const owner = 'another extension';", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unrecognized extension"):
                setup["configure"](home, {"python": ["python3"]})
            self.assertIn("another extension", entry.read_text(encoding="utf-8"))
            self.assertFalse((home / "settings.json").exists())
