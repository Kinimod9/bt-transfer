<p align="right">
  <a href="README.md"><img src="./assets/lang-en-active.svg" alt="English" width="88" height="26"></a>&nbsp;<a href="README.de.md"><img src="./assets/lang-de.svg" alt="Deutsch" width="92" height="26"></a>
</p>

<div align="center">

<img src="./assets/banner.svg" alt="bt-transfer — Send and receive files over Bluetooth on Linux" width="100%">

<p>
  <img src="./assets/badge-python.svg" alt="Python 3" width="88" height="26">&nbsp;&nbsp;<img src="./assets/badge-linux.svg" alt="Linux" width="70" height="26">&nbsp;&nbsp;<a href="LICENSE"><img src="./assets/badge-license.svg" alt="MIT License" width="107" height="26"></a>
</p>

<p>
  <sub><a href="#quick-start">Quick Start</a> · <a href="#the-window">The Window</a> · <a href="#sending">Sending</a> · <a href="#receiving">Receiving</a> · <a href="#how-it-works">How it works</a> · <a href="#security-notes">Security Notes</a> · <a href="#troubleshooting">Troubleshooting</a></sub>
</p>

</div>

**Send files to a phone and receive files from it over Bluetooth – from the terminal or from a
small window, using nothing but BlueZ and PyGObject.**

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>📤 bt_send.py</h3>
      Sends one or more files to a <b>paired device</b>, picked by address or by part of its
      name. Shows progress, waits until the phone has accepted, and its <b>exit code tells you
      whether every file arrived</b> – handy in scripts.
    </td>
    <td width="33%" valign="top">
      <h3>📥 bt_receive.py</h3>
      Accepts files pushed from a phone and puts them into a folder. <b>Only paired devices</b>
      by default (a filter, see <a href="#security-notes">Security Notes</a>), <b>never overwrites</b> a file, and loses nothing when you send many photos at
      once. Runs as a systemd user service.
    </td>
    <td width="33%" valign="top">
      <h3>🪟 bt_transfer_gui.py</h3>
      A <b>small GNOME window</b> (GTK 4 + libadwaita) for both: pick the device, choose or drop
      files, watch each file's progress. A second tab switches the receiving service on and off
      and lists the newest received files. English or German, following the system language.<br><br>
      <a href="#the-window">→ The window</a>
    </td>
  </tr>
</table>

## Quick Start

```bash
# Debian/Ubuntu. Elsewhere: install BlueZ, its obexd and PyGObject from your distribution
sudo apt install bluez bluez-obexd python3-gi

git clone https://github.com/Kinimod9/bt-transfer.git
cd bt-transfer

python3 bt_send.py --list                    # paired devices
python3 bt_send.py phone photo.jpg notes.pdf # send (accept on the phone)
python3 bt_receive.py                        # receive into ~/Bluetooth, Ctrl+C to stop
```

Pair the phone first (system settings or `bluetoothctl`: `scan on`, `pair <address>`,
`trust <address>`).

## The Window

<table>
  <tr>
    <td width="50%"><img src="./assets/screenshot-send.png" alt="Send tab: device, three files, one sent, one at 48 %"></td>
    <td width="50%"><img src="./assets/screenshot-receive.png" alt="Receive tab: service on, folder, newest received files"></td>
  </tr>
</table>

```bash
python3 bt_transfer_gui.py                 # or with files: python3 bt_transfer_gui.py photo.jpg
```

- **Send:** choose the device, drag files into the window or press *Choose files…*, then
  *Send to …* and accept on the phone. Each file shows *sent*, *declined or failed* (reason in
  the tooltip) or *timed out*; *Cancel* stops the transfer. Sending runs `bt_send.py`, so the
  window and the terminal behave the same. Newly paired devices appear by themselves.
- **Receive:** shows whether the receiving service runs (switch = `systemctl --user start/stop`),
  the target folder and the newest files; new files appear by themselves, and while the *Send*
  tab is open a short message tells you that something arrived. A second switch, *Accept from
  all devices*, lets strangers send too (off by default; see [Security Notes](#security-notes)).
  Receiving itself is done by the service – set it up first
  ([Run it as a service](#run-it-as-a-service)).
- **Colours:** blue for actions and progress, green for success, red only for errors – the same
  on every system accent colour, in light and dark mode.
- Needs **GTK 4.12+ and libadwaita 1.6+** (Debian/Ubuntu: `sudo apt install gir1.2-adw-1`).

Add it to the app menu (the `.desktop` file needs the full path):

```bash
cp io.github.kinimod9.BtTransfer.desktop ~/.local/share/applications/
sed -i "s|/path/to/bt-transfer|$PWD|" ~/.local/share/applications/io.github.kinimod9.BtTransfer.desktop
```

Optional settings in `~/.config/bt-transfer/gui.json` (the last device is remembered by itself):

```json
{ "service": "bt-receive.service", "receive_dir": "~/Bluetooth" }
```

`receive_dir` is only needed if it differs from the service's `--dir`; `service` only if your
unit has another name.

## Sending

```text
bt_send.py --list
bt_send.py [--timeout S] DEVICE FILE [FILE ...]
```

| Argument | Meaning |
|---|---|
| `DEVICE` | Bluetooth address (`AA:BB:CC:DD:EE:FF`) or part of the name of a paired device (`phone`, case ignored; must match exactly one device) |
| `FILE` | one or more files; they are sent one after another in one connection |
| `--timeout S` | seconds to wait per file, **including the time you need to tap "accept" on the phone** (default 120) |
| `--list` | show paired devices and exit |

Output:

```text
[1/2] photo.jpg (2.1 MB) -> AA:BB:CC:DD:EE:FF - accept it on the device
   48 %  1.0 MB of 2.1 MB
  complete
[2/2] notes.pdf (103.2 KB) -> AA:BB:CC:DD:EE:FF - accept it on the device
  complete
2 of 2 sent
```

Exit code: **0** every file `complete` · **1** a file failed, was declined, timed out or the
device could not be reached · **2** wrong usage (no such file, no matching device).

> [!TIP]
> The very first connection after a while sometimes fails with *Timed out waiting for response*.
> Just run the command again.

## Receiving

```text
bt_receive.py [--dir DIR] [--allow MAC ...] [--any] [--settings FILE] [--cache-dir DIR]
```

| Option | Meaning |
|---|---|
| `--dir DIR` | where received files go (default `~/Bluetooth`) |
| `--allow MAC` | accept only from this device **instead of** all paired devices (it need not be paired); repeat for several devices |
| `--any` | accept from **every** device that can connect – not recommended |
| `--settings FILE` | `{"accept_from_any_device": true}` in this file works like `--any`; read for every push, so it can be switched on and off without a restart – the window's *Accept from all devices* switch writes it (default `~/.config/bt-transfer/receive.json`; missing or unreadable = off) |
| `--cache-dir DIR` | obexd's own receive folder (default `~/.cache/obexd`; only change it if obexd runs with `--root`) |

Without `--allow` or `--any`, files are accepted from **devices paired with this computer**,
everything else is refused.

Output, one line per event:

| Line | Meaning |
|---|---|
| `ACCEPT: photo.jpg` | obexd may receive the file |
| `DONE: photo.jpg (2104381 bytes)` | the file is in the target folder |
| `DONE: photo.jpg ... -> stored as photo_2.jpg` | a *different* file with that name already existed |
| `... same content already there ..., not stored twice` | the identical file (SHA-256) was already there |
| `RECOVERED: ...` | a file left behind in obexd's cache was moved over (see below) |
| `REJECT: AA:BB:... (paired devices)` | sender not allowed, push refused |
| `ERROR: ...` | something went wrong; the file is kept in the cache |

### Run it as a service

So the computer is always ready to receive:

```bash
mkdir -p ~/.local/bin ~/.config/systemd/user
cp bt_receive.py ~/.local/bin/ && chmod +x ~/.local/bin/bt_receive.py
cp bt-receive.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now bt-receive
journalctl --user -u bt-receive -f        # watch what arrives
```

Options go into the `ExecStart=` line of the service file.

> [!IMPORTANT]
> obexd accepts only **one** agent. If your desktop's own Bluetooth file sharing is switched on,
> or another receiver runs, `bt_receive.py` stops with *Another obexd agent is already
> registered*. Switch the other one off first.

## How it works

Both scripts talk to **obexd**, the OBEX part of BlueZ, over the session D-Bus. No root needed.

**Sending.** `bt_send.py` creates an OPP session (`org.bluez.obex.Client1.CreateSession`),
calls `ObjectPush1.SendFile` for each file and listens for the transfer's `Status` signals.
Two pitfalls it avoids:

- **One D-Bus connection for everything.** obexd ends a session as soon as the connection that
  created it closes. A shell script with one `gdbus call` per step therefore fails at
  `SendFile` with *UnknownObject*.
- **Signals, not polling.** obexd removes the transfer object right after `complete` *and*
  after `error`. Polling the status cannot tell success from failure; the `PropertiesChanged`
  signal can.

**Receiving.** Without an agent, obexd rejects every incoming file – the phone only says
"failed". `bt_receive.py` registers as the agent (`AgentManager1.RegisterAgent`), answers each
`AuthorizePush` and moves finished files from obexd's cache to your folder. Details that took
real-world failures to find:

- **Batches.** obexd uses *one* transfer object per connection and reuses it for every file of a
  batch; `complete` is visible for well under a second before the next file starts. The script
  therefore stores the previous file as soon as obexd asks for the next one on the same object,
  instead of relying on catching `complete`.
- **No overwriting.** obexd opens files with `O_TRUNC`; a left-over file of the same name in the
  cache would end up empty, so new files get a free name there. In the target folder files are
  moved with `os.link` (fails if the name exists) instead of `rename` (silently replaces).
- **Safety net.** A file in the cache that belongs to no running transfer and has not changed for
  15 s is moved over as `RECOVERED`. Files that are still being written are never touched.
- **obexd restarts.** obexd forgets its agent when it restarts and would then reject everything.
  The script watches obexd's bus name and exits when it disappears; the service's
  `Restart=always` brings it back and it registers again.
- **Sender check.** For each push the script reads the sender address
  (`Transfer1.Session` → `Session1.Destination`) and asks bluetoothd whether that device is
  paired. A refused push gets `org.bluez.obex.Error.Rejected` – the only answer obexd treats as
  "no": on any other error, and when the agent does not answer within 60 s, obexd *accepts* the
  file. So the script answers before it logs, and refuses whenever something goes wrong.

## Security Notes

- **The sender check is a filter, not authentication.** BlueZ offers Object Push without
  authentication or encryption (`BT_IO_SEC_LOW` in `src/profile.c`), so the sender address is
  only what the other device claims. It keeps out random pushes from nearby strangers; a device
  that fakes the address of your paired phone gets through. If that matters, switch Bluetooth
  off or stop the receiver when you do not need it.
- **Default: paired devices.** Every paired device may send files – think of who you paired
  with. `--allow` accepts only the devices you name instead (they need not be paired).
- **`--any` accepts files from strangers** who can connect while your Bluetooth is on. Only use
  it briefly, if at all. The same goes for the window's *Accept from all devices* switch (it
  writes `~/.config/bt-transfer/receive.json`): switch it off again when you are done.
- Received files are **not checked**: a `.sh` or `.desktop` file arrives like a photo. Open
  unknown files with care.
- File names from the sender are reduced to a plain name (no `../`), so nothing is written
  outside the target folder.
- If the sender cannot be determined (for example with an unusual obexd), the push is refused.
- If the script is busy for more than 60 s – in practice only when it copies a very large file
  to a folder on **another drive** (`--dir` on a USB stick) – obexd stops waiting and accepts a
  push meanwhile without asking. Keep `--dir` on the same drive as your home folder.
- If obexd itself was started with `--auto-accept` (`-a`), it accepts every push **without
  asking any agent** – the sender check then never runs. Check with
  `systemctl --user cat obex.service`.

## Troubleshooting

| Problem | Try |
|---|---|
| `cannot connect ... Timed out waiting for response` | run again; phone screen on, Bluetooth on, in range |
| `cannot connect ... ServiceUnknown` | obexd missing: install it (`bluez-obexd` on Debian/Ubuntu) |
| the phone reports a failure right away | remove the pairing on both sides and pair again |
| `REJECT: ... (paired devices)` | the sender is not paired with this computer – pair it, or use `--allow` |
| `Another obexd agent is already registered` | switch off the desktop's file sharing or the other receiver |
| a received file is missing | look into `~/.cache/obexd/`; the safety net moves it after 15 s |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests need no Bluetooth and no D-Bus: a fake obexd replays batches, duplicate names,
left-over files and the sender check.

## Tested with

- Ubuntu 26.04, BlueZ 5.85, Python 3.14, PyGObject 3.56, GLib 2.88, GTK 4.22
- the window (libadwaita 1.9): on a headless GNOME Shell with a stand-in for `bt_send.py`
  (results per file, cancel, service state, new files appearing, the *all devices* switch,
  light and dark mode)
- an Android phone (Samsung Galaxy), paired and trusted: sending a file to it by part of its
  name, from the terminal and from the window; receiving photos from it with the default
  paired-devices check, also with `bt_receive.py` running as the systemd user service; the
  window's service switch stopping and starting that service
- the receive logic has been in daily use since November 2026 as a German-language predecessor
  of this script (without the sender check, which is new here). This version was also run against
  a simulated obexd on a private D-Bus – batches, duplicate names, left-over files, hanging
  transfers, obexd restarts, refused senders; that test harness is not part of this repository

## About

Built by [Kinimod9](https://github.com/Kinimod9) with the help of **Claude** (Anthropic).

## License

[MIT](LICENSE)
