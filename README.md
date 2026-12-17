# Vox

**Vox works with Codex in GNOME Terminal on Linux.**
Speak to an open Codex thread and see live captions while you talk.
Handy transcribes on your machine. Vox sends text directly to the chosen
thread without touching the clipboard, simulating keystrokes or switching windows.

[Open source · MIT license](LICENSE) · [Getting started](#1-install) · [Controller API](#4-controller-api)

## Why Vox?

**Talk to Codex. Keep the agent you get when you type.**

I built Vox because I liked talking to Codex but kept going back to the
keyboard to get work done. Voice mode felt slow to me, and too often I got
an acknowledgement when I wanted the agent to take action.

Vox changes the input, not the agent. Your words arrive as a normal text
message in your existing Codex thread, with its history, tools and permissions
intact. You can switch between speaking and typing without starting a second
conversation.

Watch the words appear in a live ribbon, correct a running task mid-turn,
or hold a key and release it to send. For example, say **“Hey Vox,
run the failing test and explain the first error.”** Pause for four seconds.
The request lands in the same thread where you would have typed it.

## What works today

Built and tested with **GNOME Terminal 3.60 on Linux**, in a GNOME Wayland
session with XWayland for the ribbon. On Debian the desktop ribbon also needs
`python3-gi-cairo` for click-through. Vox can bind to a fixed thread or use
the thread reported directly by the Codex terminal UI.
The shortcut can come from a desktop command or the XDG GlobalShortcuts
portal. The portal adapter has been tested on an isolated D-Bus session.
Other terminals and physical desktop environments have not been verified.

| What you want | What to run |
| --- | --- |
| Test the microphone without Codex | `vox mic` |
| Verify the destination without sending | `vox check` |
| Inspect available desktop shortcut options | `vox shortcut` |
| Start continuous dictation | `vox key` |
| Connect an external controller | [Push-to-talk over standard input](#4-controller-api) |

## 1. Install

Tested on a Linux desktop with Python 3.13, systemd user services,
PipeWire's PulseAudio interface, and GTK 3 under X11/XWayland.
Use Python 3.11+ with compatible model wheels. On Debian-based systems:

```sh
sudo apt install python3-pip python3-numpy python3-websockets python3-gi python3-gi-cairo \
  gir1.2-gtk-3.0 pulseaudio-utils libnotify-bin util-linux
```

Install [Handy](https://github.com/cjpais/Handy/releases/tag/v0.10.3) as
`handy` on your PATH. Start it once. Check that `handy --help` includes
`--transcribe-file` and that `handy --list-models` includes Parakeet TDT v3.
The installer targets the native Linux or AppImage data directory, not Flatpak.

```sh
git clone https://github.com/ThomazPom/Vox.git
cd Vox
/usr/bin/python3 -I install.py
export PATH="$HOME/.local/bin:$PATH"
vox mic
```

Choose the **assistant name** you want to say, then the **ribbon and command
language**. Press Enter to accept each default. The default name is Vox.
Use a distinctive name. To change it, rerun the installer:

```sh
/usr/bin/python3 -I install.py --name Nova --lang en
```

### Language and models

| Component | Default |
| --- | --- |
| Final transcript | Handy with Parakeet TDT 0.6B v3, Q8_0 |
| Speech and silence detection | Silero VAD 6.3, 16 kHz, ONNX Runtime |
| Partial captions | Kroko streaming Zipformer, English or French |
| Ribbon labels and spoken shortcuts | System locale with an installed language pack; otherwise English |

Downloads happen at install time. Model files are checked against SHA-256
digests. Existing matching files are reused, conflicting files are not replaced.
Use `--offline` to skip model downloads. The final model is passed to Handy per
request. **Set your spoken language in Handy**; the ribbon does not change
Handy's settings. A caption is provisional, not the final text.

English is built in. French ribbon labels and commands require a separate
trusted JSON language pack, not bundled in this repository:

```sh
/usr/bin/python3 -I install.py --lang fr --pack /path/to/fr.json --name Nova
```

The installer saves the pack in `~/.config/vox/fr.json`. Its `labels` object
maps English status names to display strings. Its `patterns` object overrides
the named regular expressions in `handy-stream.py`. Use lowercase `vox` in
wake and sign-off patterns as the placeholder for the chosen name. Only use
packs you trust: command patterns decide when messages are sent.

## 2. Choose a Codex thread

### Follow the Codex view and show captions in its footer

Select Vox as a custom MCP status-line provider in a Codex terminal UI that
supports providers in `/statusline`. Codex supplies the displayed thread’s ID
and working directory. Vox pins that target when recording starts and sends
the finished text through the existing App Server connector.

On the computer that runs the microphone, start the bridge and keep it open:

```sh
vox codex settings --target codex --display both
vox codex bridge
```

The display accepts `desktop`, `codex`, or `both`. Use `both` for the
existing desktop ribbon and the Codex footer. For `codex` alone, the caption
process uses GLib without opening a desktop window. The footer follows the
Codex refresh cycle, so it updates less often than the desktop ribbon.

When Codex App Server runs on the same computer, register this provider once:

```sh
codex mcp add vox-statusline -- "$HOME/.local/bin/vox" codex provider
```

In the TUI, open `/statusline`, choose a status-line provider and select Vox.
On older Codex builds with the experimental Custom status line switch, enable
it first. Then run `vox check` on the microphone computer. Keep one
Vox-enabled view when using a global shortcut. If two different threads
report a view at once, wait a few seconds with only the intended view open,
or choose a fixed binding. If Codex switches threads during a take, the
recording and its captions stay with the thread chosen at the start.

For a remote App Server, register the same provider on its host with
`vox codex provider --bridge /absolute/path/to/remote-vox.sock`. The provider
can also be run directly with `python3 -IB /path/to/Vox/codex_ui.py provider`.
Use an SSH reverse Unix-socket forward from that remote socket to
`$XDG_RUNTIME_DIR/vox-codex.sock` on the microphone computer. Forward the
App Server control socket in the other direction and set its local path with
`vox codex settings --socket /absolute/local/control.sock`. Keep both sockets
in private directories. Audio stays on the microphone computer. The bridge
holds partial text in memory and expires it when updates stop.

If your Codex launcher already exposes a socket per thread, set
`vox codex settings --socket-resolver /absolute/path/to/resolver` to reuse it.
Vox passes the thread ID and working directory supplied by Codex. The resolver
prints the matching absolute socket path or exits nonzero. The resolver
selects the transport, while Codex provides the identity of the destination.

```sh
ssh -NT -o ExitOnForwardFailure=yes \
  -R "/remote/private/vox.sock:$XDG_RUNTIME_DIR/vox-codex.sock" \
  -L "$XDG_RUNTIME_DIR/vox-control.sock:/remote/private/control.sock" user@server
```

### Use a fixed thread or an existing resolver

Select `vox codex settings --target bound` to use the saved binding or your
existing resolver.

Open the destination thread and leave it running. Vox needs a compatible
Codex app server with a Unix WebSocket control socket. Use the thread UUID
from Codex and its **exact absolute working directory**. In a separate shell:

```sh
vox bind /absolute/path/to/project THREAD_UUID
vox check
```

The default socket is `~/.codex/app-server-control/app-server-control.sock`.
To use another socket, append its absolute path to `vox bind`. A successful
check prints `Verified target: idle` or `Verified target: active`. Neither
command sends text. If verification fails, check the UUID, directory and
socket. Vox does not guess the most recently edited thread.

An optional executable `~/.config/vox/resolve` overrides the saved binding.
It must be owned by you and not writable by others. Print one JSON object with
`cwd`, `tid` and `socket`, or exit nonzero on ambiguity. A take keeps its
original target even if focus changes. The connector checks it again before
delivery. It starts an idle turn or steers an active one. After a timeout,
check the thread before repeating yourself.

## 3. Speak

Run `vox shortcut` to see the available options and exact local commands.
It does not register a shortcut or start recording. **Use one adapter at a
time.** Switching adapters does not change your speech model or thread.

### Option A: custom command

Use your desktop's shortcut editor (for example GNOME, KDE Plasma or Xfce)
or window manager to run a command on key press. Disable repeat if available.
Use `vox key` for taps only. For holds, bind the matching physical key to
one of the commands below. Use the absolute path printed by `vox shortcut`.

| Physical key | Command |
| --- | --- |
| Key above Tab | `~/.local/bin/vox key --physical above-tab` |
| Scroll Lock (recommended on US QWERTY) | `~/.local/bin/vox key --physical scroll-lock` |
| F13 on a programmable keyboard | `~/.local/bin/vox key --physical f13` |

Scroll Lock keeps backtick and tilde available for programming. The key
above Tab was tested on a French keyboard. Scroll Lock and F13 are covered
by simulated key tests, not physical hardware tests. Use only one binding.
The physical shortcuts above use `flock` to discard desktop repeats before
starting Python, without changing your keyboard's repeat settings.
Vox checks the configured key state while the shortcut is held; it does not
read a stream of keystrokes. Without access to the keyboard device, or if
you use plain `vox key`, only taps are available.

### Option B: XDG desktop portal

If `vox shortcut` detects GlobalShortcuts, try this in a terminal:

```sh
vox shortcut --portal --test
```

Choose the shortcut in the desktop prompt if offered. Press and release it.
Check that you see both a tap and a hold. This test never opens the microphone
or contacts Codex. The desktop may remember a shortcut you approve. If events
are missing, use option A instead. Press Ctrl+C to exit the test.

For real dictation run `vox shortcut --portal` and keep that process running.
The portal supplies both edges, so Vox does not access keyboard devices in
this mode. Ctrl+C disconnects the shortcut; a continuous session started by
this listener cancels when its owner exits. Vox does not install an autostart
entry. The portal changes only the trigger: a working systemd user session,
audio stack and X11 or XWayland for captions are still required.

### Gestures

Press once to open the default microphone. **This mode can send messages.**
Try saying “Hey Nova, list the files” and pause for four seconds. Use your
chosen name in place of Nova.

| Gesture or phrase | Effect |
| --- | --- |
| “Hey Nova” at the start | Clear the draft, take the following words and send after four seconds without another recognized word |
| “Thanks Nova” or “send now” | Send the draft immediately and keep listening |
| “send” at the end | Wait four seconds before sending |
| “clear” by itself | Discard the unsent draft |
| Tap with a draft | Send and keep listening |
| Tap without a draft | Close the microphone |
| Hold for at least 500 ms | Replace the current draft with only the held speech. Release to send, then return to the previous microphone state. Voice commands are literal during a hold. |
| Double tap within 500 ms | Cancel the remaining draft and close the microphone |

“Hey Codex” also works. The standalone word “baby” is an additional immediate
send command. Background speech can trigger commands. Only the last five
minutes of draft sections are retained; silence does not close the microphone.
To stop a running session from a shell: `systemctl --user stop vox-stream.service`.

## 4. Controller API

Vox works on its own. If you maintain a controller, you can add Vox support
without changing Vox. Your application handles the hardware and translates
gestures into events. Vox handles microphone capture and transcription.

**Working example:** [XM5-PTT](https://github.com/ThomazPom/XM5-PTT) turns
the touch panel on a Sony WH-1000XM5 into a wireless push-to-talk button.
Swipe forward and hold to talk, then lift your finger to finish. With both
projects installed, try `xm5-ptt vox` for a local transcript. Run `vox check`
before using `xm5-ptt vox --send` to send on release.

Start `vox ptt` as a child process. Write one JSON object per line to its
standard input and flush each line immediately. Send events, not audio.
For example, replace `example_input` with a source name from
`pactl list short sources`:

```jsonl
{"event":"down","id":1,"source":"example_input"}
{"event":"up","id":1,"source":"example_input"}
```

- Send `down` on press and `up` on release. Use the same integer ID and
  source for both. Ignore key repeats and start each new take with a new ID.
- To discard a take, send `cancel` instead of `up`. A mismatched release,
  a closed pipe or a five-minute timeout also discards the recording.
- By default Vox prints the transcript locally. Only use `vox ptt --send`
  after the user opts in and `vox check` succeeds. The destination is
  selected at press time. No wake word is required.

This interface displays the live ribbon during a hold, independently of
the desktop shortcut. Device setup belongs in the controller's documentation.

### Continuous input

Run `vox listen --source example_input` with a dedicated stdin pipe. Write
`clear` or `send` followed by a newline and flush. Both commands keep the
microphone open, even with an empty draft. Spoken commands still apply.
Close the pipe to discard the current draft and stop this listener.
Transcripts go to stdout unless you explicitly add `--send`. The listener
uses the specified source, never the default microphone as a fallback.

### Show a controller message

```sh
vox message --source XM5 "Center push-to-talk"
```

Any local application can show plain text in the ribbon for 2.2 seconds.
This works even when dictation is off. It does not open a microphone, load a
speech model, send to Codex or create a desktop notification. The command
returns when the message disappears. Use a child process in an event loop.
Source labels accept 1–32 characters, messages 1–512. The active language
pack can translate an exact message through its `labels` map.

## 5. Choose the recording host and display

The microphone and both speech passes run on the recording host. A renderer
receives captions only and can run on a different desktop. The assistant
integration owns the selected CLI session; Vox does not inject keystrokes or
install an OS key hook for these CLI integrations.

| Recording host | Desktop ribbon | In the CLI |
|---|---|---|
| Linux | Local GTK | Codex MCP status-line provider or Copilot extension |
| WSL | Windows host by default, or local GTK with `VOX_RIBBON=local` | Same integrations for the CLI running in WSL |
| Native Windows | Native ribbon without focus or taskbar button | Copilot extension with the native recorder; the Codex provider and App Server connector have not been ported to Windows |

`VOX_RIBBON=auto` uses the Windows host renderer on WSL when Windows Python
(`py.exe`) is available. `VOX_RIBBON=local` keeps GTK on the WSL side.
For another renderer, set `VOX_RIBBON` to a JSON argument array. It receives
UTF-8 JSON Lines over stdin, for example
`{"mode":"Preview","label":"Vox · Preview","text":"Hello"}`. Close the display
on EOF. No audio crosses this interface.

### Native Windows recorder

From the Vox checkout in PowerShell, with native 64-bit Python 3.12:

```powershell
py -3.12 -m venv "$env:LOCALAPPDATA\Vox\venv"
$voxPython = "$env:LOCALAPPDATA\Vox\venv\Scripts\python.exe"
& $voxPython -m pip install --only-binary=:all: -r .\requirements-windows.txt
& $voxPython .\vox-windows.py --lang fr download-model
& $voxPython .\vox-windows.py --lang fr record
```

Press Enter to finalize or Escape to discard. `devices` lists the native
input device indexes for `record --source INDEX`. `ptt` uses the JSON Lines
controller API above with `"source":"default"` or a device index as a
string. The default final transcript comes from Kroko; use
`--handy 'C:\path\Handy.exe'` before `record` or `ptt` to use an installed
native Handy model for the final pass. `--no-ribbon` disables the desktop
display. Neither command starts WSL or sends to an assistant on its own.

### Copilot CLI extension

**Ask your coding agent:** “Install `ThomazPom/Vox` for the Copilot CLI I'm
using, in my normal profile, without a new launcher.” From a Vox checkout
containing `install-copilot-extension.py`, the agent should use the
interpreter from the **same OS as Copilot**:

| Where `copilot` runs | What the agent runs from the Vox checkout |
|---|---|
| Windows PowerShell | `py -3.12 .\install-copilot-extension.py --lang fr` |
| Linux or WSL | `python3 install-copilot-extension.py --lang fr` |

On Linux/WSL the Copilot installer needs Python with `venv` and the
PulseAudio client tools `parec` and `pactl` (`pulseaudio-utils` on Debian
and Ubuntu). Use `--pulse-root /path/to/extracted/packages` to reuse a
local copy of those tools. It runs live and final recognition locally
with Kroko, without Handy; to use the local GTK ribbon, also install
GTK and its Python bindings listed in [Install](#1-install). If the
agent is in WSL but Copilot is native Windows, invoke the Windows installer
with `py.exe -3.12 "$(wslpath -w "$PWD/install-copilot-extension.py")" --lang fr`.
Use `--lang en` for English or `--source` to select a microphone explicitly.
The installer uses the current user's Copilot profile, enables experimental
extensions, preserves unrelated footers, and does not approve Vox on the
user's behalf. On Windows it installs the local backend under `%LOCALAPPDATA%`
so the checkout is no longer needed at runtime. Restart `copilot` after
installation. If you run Copilot on both Windows and WSL, install once
in each environment: sharing `session-state` alone does not share settings
or extensions. For Codex on Linux/WSL, follow the
[MCP provider setup](#follow-the-codex-view-and-show-captions-in-its-footer)
instead; the Copilot installer does not change Codex settings.

<details>
<summary>Manual Copilot installation</summary>

Copy [`integrations/copilot/vox`](integrations/copilot/vox) into your Copilot
configuration directory under `extensions/vox`. Enable extensions as
allowed by your Copilot settings and policy. Add `config.json` to that copy
with `backend` (an executable and arguments, no shell) and `source`:

```json
{
  "backend": ["/home/me/.local/bin/vox", "ptt"],
  "source": "my_pulse_microphone"
}
```

Use the source printed by `pactl get-default-source` on Linux or WSL. For
native Windows, set `backend` to the Windows venv's `python.exe`, the full
path to `vox-windows.py`, and `ptt`; set `source` to `"default"` or a device
index string. Paths in JSON can use forward slashes on Windows.

In Copilot settings, point `statusLine.command` at `caption.py` in the
installed extension with Python (`python3 /path/to/caption.py`, or
`py.exe -3.12 "C:\path\to\caption.py"` on Windows); use a one-second refresh.
If you already use a custom footer, keep it and choose desktop instead.
</details>

Run Copilot normally:

- `/vox start` starts the microphone; `/vox send` finalizes the take and
  submits its text to this session; `/vox cancel` discards it.
- `/vox display footer` or `/vox display desktop` selects where captions
  appear for the next take. The footer defaults to per-session captions and
  shows nothing in unrelated sessions.

The extension activates on demand and uses Copilot's session API to submit.
This intentionally does not intercept `²` in the composer: the extension API
does not expose those key events.

## Privacy and troubleshooting

- Local transcription uses a temporary WAV in the session runtime directory.
  Text sent to Codex follows the destination's data policy. Preview output
  can appear on screen or in terminal scrollback.
- Missing captions? Check XWayland, GTK 3 and the language-specific Kroko
  directory. A missing preview does not stop recording.
- Use `vox transcribe` with raw signed 16-bit little-endian mono PCM at 16 kHz
  on stdin to test Handy without sending anything.
- Settings live in `~/.config/vox`. The user installation, binding and model
  directories live in `~/.local/state/vox`. To uninstall, stop dictation,
  unbind the shortcut, and remove those Vox directories and `~/.local/bin/vox`.
  The final model is shared with Handy; manage it there.

## Tests

```sh
/usr/bin/python3 -B -m unittest discover
VOX_TEST_DISPLAY=1 xvfb-run -a /usr/bin/python3 -B -m unittest discover
```

The second command also tests the ribbon. The shortcut integration test uses
`dbus-run-session`. Tests need no real thread or microphone.

## License

Vox is open source under the [MIT License](LICENSE). Fork it, change the
commands, or build a controller for another device. The speech models,
Handy, Codex and other dependencies have their own terms.
