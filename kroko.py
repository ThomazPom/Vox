"""Vox's local streaming speech recognizer, independent of the ribbon."""

import sys


class Kroko:
    def __init__(self, model, libraries=None, *, sample_rate=16000):
        files = {name: model / (name + ".onnx") for name in ("encoder", "decoder", "joiner")}
        files["tokens"] = model / "tokens.txt"
        if not all(path.is_file() and path.stat().st_size for path in files.values()):
            raise FileNotFoundError(f"Incomplete Kroko model: {model}")
        if libraries is not None:
            sys.path.insert(0, str(libraries))
        import numpy as np
        import sherpa_onnx
        self.np = np
        self.sample_rate = sample_rate
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            **{name: str(path) for name, path in files.items()}, num_threads=1)
        self.reset()

    def reset(self):
        self.stream = self.rec.create_stream()

    def feed(self, pcm):
        if pcm is None:
            samples = self.np.zeros(self.sample_rate * 8 // 5, dtype=self.np.float32)
        else:
            samples = self.np.frombuffer(pcm, dtype="<i2").astype(self.np.float32) / 32768
        self.stream.accept_waveform(self.sample_rate, samples)
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        return self.rec.get_result(self.stream).strip()
