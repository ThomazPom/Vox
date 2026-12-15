"""Exercise Vox on an isolated D-Bus session without changing real shortcuts."""

from pathlib import Path
import os
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch
import runpy

from gi.repository import GLib, Gio

ROOT = Path(__file__).resolve().parent
portal = runpy.run_path(str(ROOT / "shortcut.py"))
DEST, PATH, API = (portal[name] for name in ("DEST", "PATH", "API"))
SESSION = PATH + "/session/test/vox"


class GestureTests(unittest.TestCase):
    def test_repeat_and_disconnect(self):
        actions = []
        button = portal["Button"](lambda t, held: actions.append(held))
        button.change(False)
        button.change(True)
        button.change(True)
        self.assertEqual(len(actions), 1)
        self.assertTrue(actions[0]())
        button.change(False)
        button.change(True)
        self.assertFalse(actions[0]())
        self.assertTrue(actions[1]())
        button.close()
        with self.assertRaises(OSError):
            actions[1]()

    def test_portal_loss_cancels_recording(self):
        control = runpy.run_path(str(ROOT / "handy-stream.py"))["control"]
        with patch.dict(os.environ, VOX_SHORTCUT_PID="1234"), \
                patch("os.kill", side_effect=ProcessLookupError):
            self.assertEqual(control(None, 0), "cancel")

    def test_isolated_portal(self):
        result = subprocess.run(["dbus-run-session", "--", sys.executable, "-IB",
                                 str(Path(__file__).resolve()), "--simulate"],
                                capture_output=True, text=True, timeout=9)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Test only", result.stdout)
        self.assertIn("Shortcut: F13", result.stdout)
        self.assertEqual(result.stdout.count("Pressed"), 2)
        self.assertIn("(tap)", result.stdout)
        self.assertIn("(hold)", result.stdout)


def simulate():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    root = GLib.MainLoop()
    info = Gio.DBusNodeInfo.new_for_xml(f"""<node>
      <interface name="{API}">
        <method name="CreateSession">
          <arg type="a{{sv}}" direction="in"/><arg type="o" direction="out"/>
        </method>
        <method name="BindShortcuts">
          <arg type="o" direction="in"/><arg type="a(sa{{sv}})" direction="in"/>
          <arg type="s" direction="in"/><arg type="a{{sv}}" direction="in"/>
          <arg type="o" direction="out"/>
        </method>
      </interface>
      <interface name="org.freedesktop.portal.Session">
        <method name="Close"/>
      </interface>
    </node>""")

    def handle(conn, sender, path, interface, method, params, invocation):
        if method == "Close":
            invocation.return_value(None)
            root.quit()
            return
        request = PATH + "/request/test/" + params.unpack()[-1]["handle_token"]
        if method == "CreateSession":
            response = {"session_handle": GLib.Variant("s", SESSION)}
        else:
            assert params.unpack()[0] == SESSION
            action = params.unpack()[1][0][0]
            trigger = {"trigger_description": GLib.Variant("s", "F13")}
            response = {"shortcuts": GLib.Variant("a(sa{sv})", [(action, trigger)])}

            def send(name, key):
                conn.emit_signal(sender, PATH, API, name,
                                 GLib.Variant("(osta{sv})", (SESSION, key, 0, {})))
                return False
            for delay, name, key in [(15, "Activated", "other"), (50, "Activated", action),
                                     (125, "Deactivated", action), (180, "Activated", action),
                                     (200, "Activated", action), (810, "Deactivated", action)]:
                GLib.timeout_add(delay, send, name, key)
            GLib.timeout_add(1000, lambda: child.send_signal(signal.SIGINT))
        conn.emit_signal(sender, request, "org.freedesktop.portal.Request", "Response",
                         GLib.Variant("(ua{sv})", (0, response)))
        invocation.return_value(GLib.Variant("(o)", (request,)))

    bus.register_object(PATH, info.interfaces[0], handle, None, None)
    bus.register_object(SESSION, info.interfaces[1], handle, None, None)
    reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                          "org.freedesktop.DBus", "RequestName",
                          GLib.Variant("(su)", (DEST, 4)), None, Gio.DBusCallFlags.NONE, 1000, None)
    assert reply.unpack() == (1,)
    command = [sys.executable, "-IB", "-c",
               'import runpy;runpy.run_path("shortcut.py")["main"](True, True)']
    with subprocess.Popen(command, cwd=ROOT) as child:
        try:
            GLib.timeout_add(4500, root.quit)
            root.run()
            assert child.wait(timeout=1) == 0
        finally:
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    if sys.argv[1:] == ["--simulate"]:
        simulate()
    else:
        unittest.main()
