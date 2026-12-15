"""Connect a desktop shortcut to Vox without coupling the recorder to a desktop."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import runpy
import shlex
import signal
import sys
import time
import uuid

from gi.repository import Gio, GLib

DEST = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
API = "org.freedesktop.portal.GlobalShortcuts"
ACTION = "vox-dictate"
ROOT = Path(__file__).resolve().parent


def describe():
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "unknown")
    command = shlex.quote(str(Path.home() / ".local/bin/vox"))
    print(f"Desktop: {desktop}")
    print("Custom shortcut commands (choose one):")
    print(f"  Tap only:       {command} key")
    for option in ("above-tab", "scroll-lock", "f13"):
        print(f"  {option:15} {command} key --physical {option}")
    try:
        version = Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
            DEST, PATH, "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (API, "version")), None, Gio.DBusCallFlags.NONE,
            2500, None).unpack()[0]
    except GLib.Error:
        print("GlobalShortcuts portal unavailable. Use a custom shortcut.")
    else:
        print(f"GlobalShortcuts portal v{version}. Test with: vox shortcut --portal --test")
    print("No changes made.")


class Button:
    """Pair one press with one release, even if the desktop repeats events."""

    def __init__(self, submit):
        self.submit = submit
        self.current = None
        self.closed = False

    def change(self, activated):
        if self.closed or activated == (self.current is not None):
            return
        if not activated:
            self.current = None
            return
        token = self.current = object()

        def held():
            if self.closed:
                raise OSError("Shortcut source lost")
            return self.current is token

        self.submit(time.monotonic_ns(), held)

    def close(self):
        self.closed = True
        self.current = None


class Portal:
    def __init__(self, bus, button):
        self.bus = bus
        self.button = button
        self.session = self.pending = None
        self.ready = False
        self.loop = GLib.MainLoop()
        self.error = None
        self.subscriptions = []

    def stop(self, error=None):
        self.error = error
        self.button.close()
        self.loop.quit()
        return GLib.SOURCE_REMOVE

    def subscribe(self, interface, name, path, callback):
        ident = self.bus.signal_subscribe(
            DEST, interface, name, path, None, Gio.DBusSignalFlags.NONE, callback)
        self.subscriptions.append(ident)

    def request(self, method):
        options = {"handle_token": GLib.Variant("s", "vox" + uuid.uuid4().hex)}
        if method == "CreateSession":
            options["session_handle_token"] = GLib.Variant("s", "vox" + uuid.uuid4().hex)
            args = GLib.Variant("(a{sv})", (options,))
        else:
            actions = [(ACTION, {"description": GLib.Variant("s", "Vox voice input")})]
            args = GLib.Variant("(oa(sa{sv})sa{sv})", (self.session, actions, "", options))
        self.pending, = self.bus.call_sync(DEST, PATH, API, method, args, None,
                                           Gio.DBusCallFlags.NONE, 5000, None).unpack()

    def response(self, bus, sender, path, interface, name, params):
        if path != self.pending or self.button.closed:
            return
        self.pending = None
        code, result = params.unpack()
        if code:
            self.stop("Shortcut request cancelled or denied.")
            return
        if not self.session:
            self.session = result.get("session_handle")
            if not self.session or not GLib.Variant.is_object_path(self.session):
                self.stop("Invalid portal session.")
                return
            self.subscribe("org.freedesktop.portal.Session", "Closed", self.session,
                           lambda *_: self.stop("Shortcut session closed."))
            try:
                self.request("BindShortcuts")
            except GLib.Error as exc:
                self.stop(str(exc))
        else:
            self.bound(result.get("shortcuts", []))

    def bound(self, shortcuts):
        binding = dict(shortcuts).get(ACTION)
        if binding is None:
            self.stop("No Vox shortcut was assigned.")
            return
        self.ready = True
        print("Shortcut:", binding.get("trigger_description") or "registered", flush=True)

    def event(self, bus, sender, path, interface, name, params):
        session, *values = params.unpack()
        if not self.ready or session != self.session:
            return
        if name == "ShortcutsChanged":
            self.bound(values[0])
        elif values[0] == ACTION and name in ("Activated", "Deactivated"):
            self.button.change(name == "Activated")

    def run(self):
        def vanished(*_):
            self.stop("Desktop portal disconnected.")

        owner = Gio.bus_watch_name_on_connection(self.bus, DEST, Gio.BusNameWatcherFlags.NONE,
                                                  None, vanished)
        signals = [GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.stop)
                   for sig in (signal.SIGINT, signal.SIGTERM)]
        try:
            # Subscribe first; the portal can respond before the method returns.
            self.subscribe("org.freedesktop.portal.Request", "Response", None, self.response)
            self.subscribe(API, None, PATH, self.event)
            self.request("CreateSession")
            self.loop.run()
        finally:
            self.button.close()
            Gio.bus_unwatch_name(owner)
            for ident in self.subscriptions:
                self.bus.signal_unsubscribe(ident)
            for ident in signals:
                if self.loop.get_context().find_source_by_id(ident):
                    GLib.source_remove(ident)
            if self.session and GLib.Variant.is_object_path(self.session):
                try:
                    self.bus.call_sync(DEST, self.session, "org.freedesktop.portal.Session",
                                       "Close", None, None, Gio.DBusCallFlags.NONE, 1000, None)
                except GLib.Error:
                    pass
        if self.error:
            raise SystemExit(self.error)


def probe(start, held):
    print("Pressed", flush=True)
    while held():
        time.sleep(.01)
    elapsed = (time.monotonic_ns() - start) / 1e6
    print(f"Released: {elapsed:.0f} ms ({'hold' if elapsed >= 500 else 'tap'})", flush=True)


def main(portal, test):
    if not portal:
        return describe()
    if test:
        print("Test only: no microphone or delivery.", flush=True)
        handler = probe
    else:
        handler = runpy.run_path(str(ROOT / "key"))["gesture"]
        os.environ["VOX_SHORTCUT_PID"] = str(os.getpid())
    print("Keep this process running. Ctrl+C disconnects the shortcut.", flush=True)

    def invoke(start, held):
        try:
            handler(start, held)
        except Exception:
            print("Gesture interrupted. Check the shortcut, microphone and thread.", file=sys.stderr)

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        with ThreadPoolExecutor(max_workers=1) as pool:
            Portal(bus, Button(lambda *args: pool.submit(invoke, *args))).run()
    except GLib.Error as exc:
        raise SystemExit(f"Desktop shortcut failed: {exc.message}. Try vox key.") from None
