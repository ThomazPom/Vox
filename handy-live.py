#!/usr/bin/python3 -I
"""Show optional live captions in a desktop ribbon or in Codex."""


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
ribbon_io = runpy.run_path(str(ROOT / "ribbon.py"))
Recognizer = runpy.run_path(str(ROOT / "kroko.py"))["Kroko"]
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


def kroko():
    return Recognizer(ROOT / ("kroko-" + lang), ROOT / "sherpalib")


class Desktop:
    def __init__(self, message=None):
        self.message = message
        self.external = self.local = None
        command, self.auto = ribbon_io["selection"](ROOT)
        if command:
            try:
                self.external = ribbon_io["ExternalRibbon"](command)
            except OSError as error:
                self.failed(error)
        else:
            self.open_local()

    def open_local(self):
        try:
            desktop_ui()
            if not Gtk.init_check()[0]:
                raise RuntimeError("no local graphical display")
            self.local = Ribbon(self.message)
        except (ImportError, ValueError, RuntimeError) as error:
            print(f"Vox ribbon: {error}", file=sys.stderr)

    def failed(self, error):
        print(f"Vox ribbon: {error}", file=sys.stderr)
        if self.external is not None:
            self.external.close()
            self.external = None
        if self.auto:
            self.open_local()

    def paint(self, mode, text, suffix=""):
        if self.external is not None:
            destination = os.environ.get("VOX_DEST")
            prefix = f"{labels.get(destination, destination)} · " if destination else ""
            label = f"{assistant} · {prefix}{labels.get(mode, mode)}{suffix}"
            if self.message:
                label, text = self.message
                text = labels.get(text, text)
            elif mode == "Error":
                text = labels.get(text, text)
            try:
                self.external.paint(mode, label, text[-768:])
            except OSError as error:
                self.failed(error)
        if self.local is not None and not self.message:
            self.local.paint(mode, text, suffix)

    def close(self):
        if self.external is not None:
            self.external.close()
        if self.local is not None:
            self.local.win.destroy()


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
        self.ribbon = Desktop() if display in ("desktop", "both") else None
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
        for engine in ((kroko, Vosk) if lang == "fr" else (kroko,)):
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
                self.engine = Vosk() if isinstance(self.engine, Recognizer) else None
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
        if self.ribbon and (view != self.last or self.ribbon.external is not None):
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
            if self.ribbon:
                self.ribbon.close()


if __name__ == "__main__":
    if sys.argv[1] == "--render":
        desktop_ui()
        if not Gtk.init_check()[0]:
            sys.exit("Vox ribbon: no local graphical display")
        window = Ribbon()
        loop = GLib.MainLoop()
        pending = bytearray()

        def display_frame(fd, condition):
            block = os.read(fd, 65536) if condition & GLib.IO_IN else b""
            if not block:
                loop.quit()
                return False
            pending.extend(block)
            try:
                while (newline := pending.find(b"\n")) >= 0:
                    view = json.loads(pending[:newline])
                    del pending[:newline + 1]
                    window.paint(view["mode"], view["text"], source=view["label"])
                if len(pending) > 4096:
                    raise ValueError("snapshot exceeds 4096 bytes")
            except (ValueError, KeyError, TypeError) as error:
                print(f"Vox ribbon: invalid snapshot: {error}", file=sys.stderr)
                loop.quit()
                return False
            return True

        GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, display_frame)
        loop.run()
        window.win.destroy()
    elif sys.argv[1] == "--message":
        desktop = Desktop(sys.argv[2:])
        loop = GLib.MainLoop()

        def paint_message():
            desktop.paint("Preview", "")
            if not (desktop.external or desktop.local):
                GLib.idle_add(loop.quit)
                return False
            return True

        try:
            if paint_message():
                GLib.timeout_add(100, paint_message)
                GLib.timeout_add(2200, loop.quit)
                loop.run()
        finally:
            desktop.close()
        if not (desktop.external or desktop.local):
            sys.exit(1)
    else:
        display = codex_ui["settings"]()["display"]
        if os.environ.get("VOX_RIBBON"):
            display = "both" if display == "codex" else display
        with socket.socket(fileno=int(sys.argv[1])) as channel:
            Preview(channel, display).run()
