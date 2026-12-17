#!/usr/bin/python3 -I
"""Show optional live captions in a non-interactive GTK ribbon."""


import json
import os
import runpy
from pathlib import Path
import socket
import sys
import time

import gi
from gi.repository import GLib


def desktop_ui():
    global cairo, Gdk, Gtk, Pango
    os.environ["GDK_BACKEND"] = "x11"
    import cairo
    gi.require_foreign("cairo")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk, Pango


if os.getenv("VOX_TEST_DISPLAY"):
    desktop_ui()


ROOT = Path(__file__).resolve().parent
language = runpy.run_path(str(ROOT / "language.py"))
codex_ui = runpy.run_path(str(ROOT / "codex_ui.py"))
lang, labels, _ = language["load"]() if __name__ == "__main__" else ("en", {}, {})
assistant = language["assistant"]() if __name__ == "__main__" else "Vox"
MARGIN = 12
COLORS = {
    "Listening": "#68e5c4", "Preview": "#68e5c4", "Processing": "#b9adff",
    "Draft": "#93c5fd", "Sending": "#ffd484", "Sent": "#68e5c4",
    "Cleared": "#93c5fd", "Error": "#ff9f93",
}


class Ribbon:
    def __init__(self, message=None):
        win = self.win = Gtk.Window(type=Gtk.WindowType.POPUP)
        title = "Dictation · local preview"
        win.set_title(labels.get(title, title))
        win.set_accept_focus(False)
        win.set_focus_on_map(False)
        win.set_keep_above(True)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_decorated(False)
        win.set_resizable(False)
        screen = win.get_screen()
        if screen.is_composited() and screen.get_rgba_visual():
            win.set_visual(screen.get_rgba_visual())
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            window { background: transparent; }
            #ribbon { background: rgba(18,23,32,.96); border-radius: 14px;
                      border: 1px solid #485363; padding: 5px 12px; }
            label { font: 14px Cantarell, sans-serif; color: #f5f7fb; }
            #mode { font: bold 12px Cantarell, sans-serif; }
        """)
        Gtk.StyleContext.add_provider_for_screen(screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        box = Gtk.Box(spacing=10)
        box.set_name("ribbon")
        win.add(box)
        self.mode = Gtk.Label()
        self.mode.set_name("mode")
        self.text = Gtk.Label(xalign=0)
        self.text.set_single_line_mode(True)
        self.text.set_max_width_chars(1)
        self.text.set_ellipsize(Pango.EllipsizeMode.START)
        self.text.set_no_show_all(True)
        box.pack_start(self.mode, False, False, 0)
        box.pack_start(self.text, True, True, 0)
        win.connect("size-allocate", self.place)
        screen.connect("monitors-changed", self.fit)
        win.realize()
        win.get_window().input_shape_combine_region(cairo.Region(), 0, 0)
        if message is None:
            self.paint("Listening", "")
        else:
            source, text = message
            self.paint("Preview", labels.get(text, text), source=source)
        win.show_all()

    def area(self):
        display = self.win.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        return monitor.get_workarea()

    def place(self, win, allocation):
        area = self.area()
        win.move(area.x + area.width - allocation.width - MARGIN, area.y + 6)

    def fit(self, *_):
        width = -1
        if self.text.get_visible():
            available = self.area().width
            label = self.text.create_pango_layout(self.text.get_text())
            chrome = self.win.get_child().get_preferred_width()[0] - self.text.get_preferred_width()[0]
            width = min(available - 2 * MARGIN, chrome + label.get_pixel_size()[0])
        self.win.set_size_request(width, -1)
        self.win.resize(1, 1)

    def paint(self, mode, text, suffix="", *, source=None):
        color = COLORS[mode]
        label = os.environ.get("VOX_DEST")
        prefix = f"{labels.get(label, label)} · " if label else ""
        status = GLib.markup_escape_text(f"{assistant} · {prefix}{labels.get(mode, mode)}{suffix}")
        if source:
            status = GLib.markup_escape_text(" ".join(source.split()))
        self.mode.set_markup(f'<span foreground="{color}">●  {status}</span>')
        if mode == "Error":
            text = labels.get(text, text)
        self.text.set_text(" ".join(text.split())[-1024:])
        self.text.set_visible(bool(text))
        self.fit()


class Kroko:
    def __init__(self):
        files = {name: ROOT / ("kroko-" + lang) / (name + ".onnx")
                 for name in ("encoder", "decoder", "joiner")}
        files["tokens"] = ROOT / ("kroko-" + lang) / "tokens.txt"
        if not all(path.is_file() and path.stat().st_size for path in files.values()):
            raise FileNotFoundError("Incomplete Kroko model")
        sys.path.insert(0, str(ROOT / "sherpalib"))
        import numpy as np
        import sherpa_onnx
        self.np = np
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            **{name: str(path) for name, path in files.items()}, num_threads=1)
        self.reset()

    def reset(self):
        self.stream = self.rec.create_stream()

    def feed(self, pcm):
        if pcm is None:
            samples = self.np.zeros(25600, dtype=self.np.float32)
        else:
            samples = self.np.frombuffer(pcm, dtype="<i2").astype(self.np.float32) / 32768
        self.stream.accept_waveform(16000, samples)
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        return self.rec.get_result(self.stream).strip()


class Vosk:
    def __init__(self):
        sys.path.insert(0, str(ROOT / "vosklib"))
        import vosk
        vosk.SetLogLevel(-1)
        self.model = vosk.Model(str(ROOT / "vosk-model-small-fr-0.22"))
        self.rec = vosk.KaldiRecognizer(self.model, 16000)

    def reset(self):
        self.rec.Reset()

    def feed(self, pcm):
        if pcm is None:
            return json.loads(self.rec.FinalResult()).get("text", "")
        if self.rec.AcceptWaveform(pcm):
            return json.loads(self.rec.Result()).get("text", "")
        return json.loads(self.rec.PartialResult()).get("partial", "")


class Preview:
    def __init__(self, channel, display="desktop"):
        self.channel = channel
        self.ribbon = Ribbon() if display in ("desktop", "both") else None
        self.codex = display in ("codex", "both")
        self.caption = None
        self.loop = GLib.MainLoop()
        self.engine = None
        self.streaming = False
        self.partial = ""
        self.draft = ""
        self.flash = None
        self.until = 0
        self.last = None
        self.state = ("Listening", "")
        self.active = 0
        GLib.timeout_add(100, self.render)
        channel.send(b"ready")
        GLib.idle_add(self.load)

    def load(self):
        for engine in ((Kroko, Vosk) if lang == "fr" else (Kroko,)):
            try:
                self.engine = engine()
                break
            except Exception:
                continue
        GLib.io_add_watch(self.channel.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.read)
        return False

    def update_engine(self, pcm=None, *, reset=False):
        if not self.engine:
            return
        try:
            if reset:
                self.engine.reset()
                return
            text = self.engine.feed(pcm)
            if text:
                self.partial = text
        except Exception:
            try:
                self.engine = Vosk() if isinstance(self.engine, Kroko) else None
            except Exception:
                self.engine = None

    def read(self, _fd, condition):
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            self.loop.quit()
            return False
        packet = self.channel.recv(65536)
        if not packet:
            self.loop.quit()
            return False
        if packet[:1] == b"A":
            self.streaming = True
            self.update_engine(packet[1:])
            return True
        mode, value, suffix = json.loads(packet)
        self.active = time.monotonic()
        if mode == "thread":
            if self.caption:
                self.caption.close()
            self.caption = codex_ui["Caption"](value) if self.codex and value else None
        elif mode == "destination":
            os.environ["VOX_DEST"] = value
            self.flash = self.last = None
            self.state = ("Listening", "")
            self.draft = self.partial = ""
        elif mode == "reset":
            self.partial = ""
            self.streaming = False
            self.update_engine(reset=True)
        elif mode == "flash":
            self.flash = (suffix, value, "")
            self.until = self.active + 2.2
        else:
            if mode == "Processing" and self.streaming:
                self.streaming = False
                self.update_engine()
            self.state = (mode, suffix)
            self.draft = value
        return True

    def render(self):
        now = time.monotonic()
        mode, suffix = self.state
        text = self.draft
        if mode in ("Preview", "Processing"):
            text = (text + " " + self.partial).strip()
            if not text:
                text = "· " * (1 + int(now * 4) % 3)
        if mode == "Draft" and now - self.active > 12:
            text = ""
        view = (mode, text, suffix)
        if self.flash and now < self.until and mode != "Preview":
            view = self.flash
        if view != self.last:
            if self.ribbon:
                self.ribbon.paint(*view)
            self.last = view
        if self.caption:
            shown_mode, shown_text, shown_suffix = view
            self.caption.paint(labels.get(shown_mode, shown_mode) + shown_suffix, shown_text)
        return True

    def run(self):
        try:
            self.loop.run()
        finally:
            if self.caption:
                self.caption.close()


if __name__ == "__main__":
    if sys.argv[1] == "--message":
        desktop_ui()
        ribbon = Ribbon(message=sys.argv[2:])
        GLib.timeout_add(2200, Gtk.main_quit)
        Gtk.main()
    else:
        display = codex_ui["settings"]()["display"]
        if display == "desktop":
            desktop_ui()
        elif display == "both":
            try:
                desktop_ui()
                if not Gtk.init_check()[0]:
                    display = "codex"
            except ImportError:
                display = "codex"
        with socket.socket(fileno=int(sys.argv[1])) as channel:
            Preview(channel, display).run()
