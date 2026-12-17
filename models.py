"""Fetch pinned voice assets without changing the model selected in Handy."""

import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
import zipfile

BASE = "https://huggingface.co/"
PREVIEW = {
    "en": ("572aaf4e2e0c603c3fc2a574d096e755a178faa1", [
        "455ba38466fce8d5a57e7db68a323b684079ca4d9e1dd93a740d9b2429aae3b1",
        "d4881c57449d581e0770fd53fa66c2fdc6cd167d92ece7c715e603defc96d9d4",
        "d406f616736350e2a7df3e39398b78eb2fc1a2ca6973a19d3853fa3227e25b52",
        "396dbeb5f4858875690716084f54e90d339679d0ba3e6b5b584f3d7589254d2d",
    ]),
    "fr": ("08b84b7b7cf519be9817e9c16919d96a7a8bad91", [
        "6aed547570e3ab5afc05429a017cedd3a056c16df3baa5703f02461cefa25bac",
        "e02facae1daf6f1f13da67ea3ace7c722516d0868d1768d78c0580bc22cc0c5b",
        "a51eec759bcdcaae2614686fa2a8b57417b2d420dd55a5a5558b388d35a9b2b6",
        "fedfb9c844bfb2bf14171f8184863e3d617b815a8667bdd9fc9a3149fde73298",
    ]),
}


def fetch(path, url, expected, member=None):
    if path.exists():
        with path.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() == expected:
                return
        raise ValueError(f"Existing model differs: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    print("Downloading", path.name, flush=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        target = Path(tmp) / "download"
        with urlopen(url, timeout=90) as response, target.open("wb") as out:
            if member:
                with zipfile.ZipFile(io.BytesIO(response.read())) as archive:
                    out.write(archive.read(member))
            else:
                shutil.copyfileobj(response, out)
        with target.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != expected:
                raise ValueError(f"Invalid download: {path.name}")
        target.replace(path)


def preview(root, lang):
    revision, hashes = PREVIEW[lang]
    repo = f"csukuangfj/sherpa-onnx-streaming-zipformer-{lang}-kroko-2025-08-06"
    for filename, digest in zip(("decoder.onnx", "encoder.onnx", "joiner.onnx", "tokens.txt"), hashes):
        fetch(root / ("kroko-" + lang) / filename,
              BASE + f"{repo}/resolve/{revision}/{filename}", digest)


def setup(root, lang):
    for directory, package in (("silero", "onnxruntime==1.32.0"),
                               ("sherpalib", "sherpa-onnx==2.0.4")):
        dest = root / directory
        if not (dest / package.split("=")[0].replace("-", "_")).is_dir():
            subprocess.run([sys.executable, "-m", "pip", "install", "--target", dest,
                            "--only-binary=:all:", "--no-deps", package,
                            *(["sherpa-onnx-core==2.0.4"] if directory == "sherpalib" else [])],
                           check=True)
    fetch(root / "silero/silero_vad_16k_op15.onnx",
          "https://files.pythonhosted.org/packages/45/e4/"
          "5b8e7edbd7dd64c56a5f2b6794cef3479a9cf6953cd369386a94e5a45f21/"
          "silero_vad-6.3-py3-none-any.whl",
          "59892301a48e373121ff29ef512598b4e5ff7ebba1a461e05d490fb3c21b354b",
          "silero_vad/data/silero_vad_16k_op15.onnx")
    preview(root, lang)
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    name = "parakeet-tdt-0.6b-v3-Q8_0.gguf"
    fetch(data / "com.pais.handy/models" / name,
          BASE + "handy-computer/parakeet-tdt-0.6b-v3-gguf/resolve/"
          "d8d8c32cb2017c57e5307767343e97870f8a7f53/" + name,
          "5859f77944efcd8eafa23a6350731960b2b55b2203df51f319665c807d802cc7")
