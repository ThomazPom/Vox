# Vox

**Vox works with Codex in GNOME Terminal on Linux.**
Speak to an open Codex thread and see live captions while you talk.
Handy transcribes on your machine. Vox sends text directly to the chosen
thread without touching the clipboard, simulating keystrokes or switching windows.

[Open source · MIT license](LICENSE) · [Getting started](#1-install) · [Headset support](#4-optional-push-to-talk)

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
or hold a headset gesture and release to send. For example, say **“Hey Vox,
run the failing test and explain the first error.”** Pause for four seconds.
The request lands in the same thread where you would have typed it.

## What works today

Built and tested with **GNOME Terminal 3.60 on Linux**, in a GNOME Wayland
session with XWayland for the ribbon. The standard setup binds to one
thread by ID. Following the focused tab requires a separate target resolver.
Other terminals and desktops have not been verified.

| What you want | What to run |
| --- | --- |
| Test the microphone without Codex | `vox mic` |
| Verify the destination without sending | `vox check` |
| Start continuous dictation | `vox key` |
| Try a headset without sending | `xm5-ptt vox` |
| Send only when you release the gesture | `xm5-ptt vox --send` |

## 1. Install

Tested on a Linux desktop with Python 3.13, systemd user services,
PipeWire's PulseAudio interface, and GTK 3 under X11/XWayland.
Use Python 3.11+ with compatible model wheels. On Debian-based systems:

```sh
sudo apt install python3-pip python3-numpy python3-websockets python3-gi python3-gi-cairo \
  gir1.2-gtk-3.0 pulseaudio-utils libnotify-bin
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

For tap, double tap **and keyboard push-to-talk**, bind a GNOME custom
shortcut to the matching command. Replace `~/.local/bin` with its absolute
path in the desktop shortcut editor.

| Physical key | Command |
| --- | --- |
| Key above Tab | `~/.local/bin/vox key --physical above-tab` |
| Scroll Lock (recommended on US QWERTY) | `~/.local/bin/vox key --physical scroll-lock` |
| F13 on a programmable keyboard | `~/.local/bin/vox key --physical f13` |

Scroll Lock keeps backtick and tilde available for programming. The key
above Tab was tested on a French keyboard. Scroll Lock and F13 are covered
by simulated key tests, not physical hardware tests. Use only one binding.
Vox checks the configured key state while the shortcut is held; it does not
read a stream of keystrokes. Without access to the keyboard device, or if
you use plain `vox key`, only taps are available.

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

## 4. Optional push-to-talk

Install [XM5-PTT](https://github.com/ThomazPom/XM5-PTT). Run `xm5-ptt vox`,
swipe forward on the right earcup, hold at the end, speak, then release.
Check the transcript. Only after `vox check` succeeds, use
`xm5-ptt vox --send`. No wake word is required. The headset source is
selected explicitly; a missing source is not replaced by the laptop microphone.

Other controllers can pipe newline-delimited JSON to `vox ptt`. Each take
starts with `{"event":"down","id":1,"source":"bluez_input.example.0"}` and
ends with a matching `up` or `cancel`. By default this prints transcripts
locally. With `--send` it sends text to Codex.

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

The second command also tests the ribbon. Tests need no real thread or microphone.

## License

Vox is open source under the [MIT License](LICENSE). Fork it, change the
commands, or build a controller for another device. The speech models,
Handy, Codex and other dependencies have their own terms.
