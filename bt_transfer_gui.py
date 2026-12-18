#!/usr/bin/env python3
"""Window for bt-transfer: send files to a paired device, see what was received.

Sending runs bt_send.py (next to this file) as a child process, so the window
and the command line behave exactly the same. Receiving is done by the
background service (bt-receive.service, see README); the window only shows
whether it runs, switches it on/off and lists the newest files.

    bt_transfer_gui.py [--lang de|en] [FILE ...]     FILEs are added to the send list

Settings (optional) in ~/.config/bt-transfer/gui.json:
    {"service": "bt-receive.service", "receive_dir": "~/Bluetooth", "device": "AA:BB:..."}
"device" is remembered automatically after sending.
Needs GTK 4.10+ and PyGObject.
"""
import json
import locale
import os
import re
import shlex
import signal
import subprocess
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bt_send  # noqa: E402

SEND = os.path.join(HERE, "bt_send.py")
CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                      "bt-transfer", "gui.json")
APP_ID = "io.github.kinimod9.BtTransfer"
RECENT = 20  # received files shown

GERMAN = {
    "Bluetooth Files": "Bluetooth-Dateien",
    "Send": "Senden",
    "Receive": "Empfangen",
    "Device": "Gerät",
    "Refresh": "Aktualisieren",
    "No paired devices – pair your phone in the Bluetooth settings first.":
        "Keine gekoppelten Geräte – koppel dein Handy zuerst in den Bluetooth-Einstellungen.",
    "Cannot ask bluetoothd: %s": "bluetoothd antwortet nicht: %s",
    "connected": "verbunden",
    "Choose files…": "Dateien auswählen…",
    "Clear list": "Liste leeren",
    "Drop files here or choose them above.": "Dateien hierher ziehen oder oben auswählen.",
    "Cancel": "Abbrechen",
    "Remove": "Entfernen",
    "ready": "bereit",
    "waiting – accept it on the device": "wartet – bitte am Gerät annehmen",
    "sending… %d %%": "wird gesendet… %d %%",
    "✓ sent": "✓ gesendet",
    "✗ declined or failed": "✗ abgelehnt oder fehlgeschlagen",
    "✗ timed out": "✗ Zeit abgelaufen",
    "? unknown – check the device": "? unklar – am Gerät nachsehen",
    "✗ not sent": "✗ nicht gesendet",
    "✗ file not readable": "✗ Datei nicht lesbar",
    "Connecting to %s …": "Verbinde mit %s …",
    "All files sent.": "Alle Dateien gesendet.",
    "Not all files were sent.": "Nicht alle Dateien wurden gesendet.",
    "Cancelled.": "Abgebrochen.",
    "Receiving service": "Empfangsdienst",
    "on – ready to receive": "an – empfangsbereit",
    "off – nothing is received": "aus – es wird nichts empfangen",
    "not set up (%s, see README)": "nicht eingerichtet (%s, siehe README)",
    "starting…": "startet…",
    "Folder": "Ordner",
    "Open folder": "Ordner öffnen",
    "Open": "Öffnen",
    "Nothing received yet.": "Noch nichts empfangen.",
    "Newest files": "Neueste Dateien",
    "today": "heute",
    "Could not switch the service: %s": "Dienst ließ sich nicht schalten: %s",
}
LANG = "en"


def tr(text):
    return GERMAN.get(text, text) if LANG == "de" else text


def human(n):
    return bt_send.human(n).replace(".", ",") if LANG == "de" else bt_send.human(n)


def load_config():
    try:
        with open(CONFIG) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(CONFIG + ".tmp", "w") as f:
            json.dump(cfg, f, indent=2)
        os.replace(CONFIG + ".tmp", CONFIG)
    except OSError:
        pass  # only a convenience


def systemctl(*args):
    """(exit code, stdout) of 'systemctl --user ...'; (-1, '') if that fails."""
    try:
        r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=10)
        return r.returncode, r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def dir_from_service(unit):
    """--dir of the service's command line, or None."""
    _, out = systemctl("show", "-p", "ExecStart", "--value", unit)
    m = re.search(r"argv\[\]=([^;]*)", out)
    try:
        args = shlex.split(m.group(1)) if m else []
    except ValueError:
        return None
    for i, a in enumerate(args):
        if a == "--dir" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--dir="):
            return a[6:]
    return None


def label(text="", css=None, xalign=0.0, wrap=False):
    w = Gtk.Label(label=text, xalign=xalign)
    w.set_wrap(wrap)
    if css:
        w.add_css_class(css)
    return w


class SendRow:
    """One file in the send list."""

    def __init__(self, path, on_remove):
        self.path = path
        self.row = Gtk.ListBoxRow(activatable=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=6,
                      margin_bottom=6, margin_start=8, margin_end=8)
        top = Gtk.Box(spacing=8)
        name = label(os.path.basename(path))
        name.set_hexpand(True)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        try:
            size = human(os.path.getsize(path))
        except OSError:
            size = "?"
        top.append(name)
        top.append(label(size, "dim-label"))
        self.remove = Gtk.Button(icon_name="list-remove-symbolic", tooltip_text=tr("Remove"))
        self.remove.add_css_class("flat")
        self.remove.connect("clicked", lambda _b: on_remove(self))
        top.append(self.remove)
        self.status = label(tr("ready"), "dim-label")
        self.bar = Gtk.ProgressBar()
        self.bar.set_visible(False)
        box.append(top)
        box.append(self.bar)
        box.append(self.status)
        self.row.set_child(box)
        self.done = False

    def show(self, text, fraction=None, css=None, detail=None):
        self.status.set_label(text)
        self.status.set_tooltip_text(detail)
        for c in ("success", "error", "dim-label"):
            self.status.remove_css_class(c)
        self.status.add_css_class(css or "dim-label")
        if css == "error":
            self.bar.set_visible(False)
        elif fraction is not None:
            self.bar.set_visible(True)
            self.bar.set_fraction(max(0.0, min(1.0, fraction)))


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=tr("Bluetooth Files"), default_width=600,
                         default_height=640)
        self.cfg = load_config()
        self.devices = []
        self.rows = []
        self.proc = None
        self.current = None
        self.cancelled = False
        self.updating_switch = False
        self.monitor = None
        self.refresh_pending = 0

        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        header = Gtk.HeaderBar()
        header.set_title_widget(Gtk.StackSwitcher(stack=stack))
        self.set_titlebar(header)
        stack.add_titled(self.build_send(), "send", tr("Send"))
        stack.add_titled(self.build_receive(), "receive", tr("Receive"))
        self.set_child(stack)

        self.load_devices()
        self.refresh_receive()
        GLib.timeout_add_seconds(5, self.periodic)

    # ------------------------------------------------------------ send tab
    def build_send(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14)
        dev = Gtk.Box(spacing=8)
        dev.append(label(tr("Device"), "heading"))
        self.device_box = Gtk.DropDown.new_from_strings([])
        self.device_box.set_hexpand(True)
        dev.append(self.device_box)
        again = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=tr("Refresh"))
        again.connect("clicked", lambda _b: self.load_devices())
        dev.append(again)
        box.append(dev)
        self.device_note = label("", "error", wrap=True)
        self.device_note.set_visible(False)
        box.append(self.device_note)

        buttons = Gtk.Box(spacing=8)
        self.choose = Gtk.Button(label=tr("Choose files…"))
        self.choose.connect("clicked", self.on_choose)
        self.clear = Gtk.Button(label=tr("Clear list"))
        self.clear.connect("clicked", lambda _b: self.clear_list())
        buttons.append(self.choose)
        buttons.append(self.clear)
        box.append(buttons)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        self.list.set_placeholder(label(tr("Drop files here or choose them above."), "dim-label",
                                        xalign=0.5))
        scroll = Gtk.ScrolledWindow(vexpand=True, child=self.list)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box.append(scroll)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        box.add_controller(drop)

        self.message = label("", wrap=True)
        box.append(self.message)
        bottom = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.cancel = Gtk.Button(label=tr("Cancel"))
        self.cancel.connect("clicked", self.on_cancel)
        self.cancel.set_visible(False)
        self.send = Gtk.Button(label=tr("Send"))
        self.send.add_css_class("suggested-action")
        self.send.connect("clicked", self.on_send)
        bottom.append(self.cancel)
        bottom.append(self.send)
        box.append(bottom)
        self.update_buttons()
        return box

    def load_devices(self):
        try:
            self.devices = bt_send.paired_devices()
            problem = None if self.devices else tr(
                "No paired devices – pair your phone in the Bluetooth settings first.")
        except GLib.Error as e:
            self.devices, problem = [], tr("Cannot ask bluetoothd: %s") % e.message
        names = ["%s%s" % (name or mac, "  (%s)" % tr("connected") if conn else "")
                 for mac, name, conn in self.devices]
        self.device_box.set_model(Gtk.StringList.new(names))
        macs = [d[0] for d in self.devices]
        if self.cfg.get("device") in macs:
            self.device_box.set_selected(macs.index(self.cfg["device"]))
        self.device_note.set_label(problem or "")
        self.device_note.set_visible(bool(problem))
        self.update_buttons()

    def selected_mac(self):
        i = self.device_box.get_selected()
        return self.devices[i][0] if 0 <= i < len(self.devices) else None

    def add_files(self, paths):
        known = {r.path for r in self.rows}
        for p in paths:
            if p and os.path.isfile(p) and p not in known:
                r = SendRow(p, self.remove_row)
                self.rows.append(r)
                self.list.append(r.row)
                known.add(p)
        self.message.set_label("")
        self.update_buttons()

    def remove_row(self, r):
        if self.proc is None:
            self.rows.remove(r)
            self.list.remove(r.row)
            self.update_buttons()

    def clear_list(self):
        for r in list(self.rows):
            self.remove_row(r)
        self.message.set_label("")

    def on_choose(self, _button):
        dialog = Gtk.FileDialog(title=tr("Choose files…"), modal=True)

        def chosen(d, result):
            try:
                files = d.open_multiple_finish(result)
            except GLib.Error:
                return  # dialog closed
            self.add_files([files.get_item(i).get_path() for i in range(files.get_n_items())])
        dialog.open_multiple(self, None, chosen)

    def on_drop(self, _target, value, _x, _y):
        if self.proc is not None:
            return False
        self.add_files([f.get_path() for f in value.get_files()])
        return True

    def update_buttons(self):
        busy = self.proc is not None
        self.send.set_sensitive(not busy and bool(self.rows) and self.selected_mac() is not None)
        self.choose.set_sensitive(not busy)
        self.clear.set_sensitive(not busy and bool(self.rows))
        self.device_box.set_sensitive(not busy)
        self.cancel.set_visible(busy)
        for r in self.rows:
            r.remove.set_sensitive(not busy)

    def on_send(self, _button):
        mac = self.selected_mac()
        if mac is None or not self.rows or self.proc is not None:
            return
        self.cfg["device"] = mac
        save_config(self.cfg)
        for r in self.rows:
            r.done = False
            r.show(tr("ready"))
            r.bar.set_visible(False)
        self.current, self.cancelled = None, False
        name = self.device_box.get_selected_item().get_string()
        self.message.set_label(tr("Connecting to %s …") % name)
        argv = [sys.executable, "-I", "-u", SEND, "--progress", "1", mac] + [r.path for r in self.rows]
        self.proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE |
                                       Gio.SubprocessFlags.STDERR_MERGE)
        self.update_buttons()
        stream = Gio.DataInputStream.new(self.proc.get_stdout_pipe())
        self.errors = []
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self.on_line)
        self.proc.wait_async(None, self.on_exit)

    def on_line(self, stream, result):
        try:
            line, _ = stream.read_line_finish_utf8(result)
        except GLib.Error:
            line = None
        if line is None:
            return  # end of output
        self.handle_line(line)
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self.on_line)

    def handle_line(self, line):
        """Reads bt_send.py's output (see its main())."""
        m = re.match(r"\[(\d+)/(\d+)\] ", line)
        if m:
            i = int(m.group(1)) - 1
            self.current = self.rows[i] if 0 <= i < len(self.rows) else None
            if self.current is None:
                return
            if " -> " in line:
                self.message.set_label("")
                self.current.show(tr("waiting – accept it on the device"), 0.0)
            else:  # "[i/n] path: error text"
                self.current.done = True
                self.current.show(tr("✗ file not readable"), css="error")
            return
        m = re.match(r"\s+(\d+) %", line)
        if m and self.current:
            p = int(m.group(1))
            self.current.show(tr("sending… %d %%") % p, p / 100.0)
            return
        word = line.strip()
        if self.current and line.startswith("  ") and word:
            if word == "complete":
                self.current.show(tr("✓ sent"), 1.0, "success")
            elif word.startswith("timeout"):
                self.current.show(tr("✗ timed out"), css="error")
            elif word.startswith("unknown"):
                self.current.show(tr("? unknown – check the device"), css="error")
            else:
                self.current.show(tr("✗ declined or failed"), css="error", detail=word)
            self.current.done = True
            return
        if word and not re.match(r"\d+ of \d+ sent$", word) and word != "interrupted":
            self.errors.append(word)  # connection problems etc. (English, from bt_send.py)

    def on_exit(self, proc, result):
        try:
            proc.wait_finish(result)
            code = proc.get_exit_status() if proc.get_if_exited() else -1
        except GLib.Error:
            code = -1
        self.proc = None
        for r in self.rows:
            if not r.done:
                r.show(tr("✗ not sent"), css="error")
        if self.cancelled:
            text = tr("Cancelled.")
        elif code == 0:
            text = tr("All files sent.")
        else:
            text = tr("Not all files were sent.")
        if self.errors and not self.cancelled:
            text += "\n" + "\n".join(self.errors[-3:])
        self.message.set_label(text)
        self.update_buttons()

    def on_cancel(self, _button):
        if self.proc is None:
            return
        self.cancelled = True
        self.proc.send_signal(signal.SIGINT)
        proc = self.proc

        def harder():  # still there (e.g. stuck while connecting): end it
            if self.proc is proc:
                proc.send_signal(signal.SIGTERM)
            return False
        GLib.timeout_add_seconds(5, harder)

    # ------------------------------------------------------------ receive tab
    def build_receive(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14,
                      margin_bottom=14, margin_start=14, margin_end=14)
        line = Gtk.Box(spacing=10)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(label(tr("Receiving service"), "heading"))
        self.service_state = label("", "dim-label", wrap=True)
        text.append(self.service_state)
        line.append(text)
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.switch.connect("state-set", self.on_switch)
        line.append(self.switch)
        box.append(line)

        folder = Gtk.Box(spacing=10)
        ftext = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        ftext.append(label(tr("Folder"), "heading"))
        self.folder_label = label("", "dim-label")
        self.folder_label.set_ellipsize(Pango.EllipsizeMode.START)
        ftext.append(self.folder_label)
        folder.append(ftext)
        opener = Gtk.Button(label=tr("Open folder"), valign=Gtk.Align.CENTER)
        opener.connect("clicked", lambda _b: self.open_path(self.receive_dir))
        folder.append(opener)
        box.append(folder)

        box.append(label(tr("Newest files"), "heading"))
        self.received = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.received.add_css_class("boxed-list")
        self.received.set_placeholder(label(tr("Nothing received yet."), "dim-label", xalign=0.5))
        self.received.connect("row-activated", lambda _l, row: self.open_path(row.path))
        scroll = Gtk.ScrolledWindow(vexpand=True, child=self.received)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box.append(scroll)
        self.receive_dir = None
        return box

    def service(self):
        return self.cfg.get("service") or "bt-receive.service"

    def refresh_receive(self):
        self.refresh_service()
        self.list_received()

    def refresh_service(self):
        """Service state and folder; the file list only when the folder changes."""
        unit = self.service()
        _, load = systemctl("show", "-p", "LoadState", "--value", unit)
        installed = load == "loaded"
        _, state = systemctl("is-active", unit) if installed else (0, "")
        self.updating_switch = True
        self.switch.set_active(state == "active")
        self.switch.set_state(state == "active")
        self.switch.set_sensitive(installed)
        self.updating_switch = False
        if not installed:
            self.service_state.set_label(tr("not set up (%s, see README)") % unit)
        elif state == "active":
            self.service_state.set_label(tr("on – ready to receive"))
        elif state in ("activating", "reloading"):
            self.service_state.set_label(tr("starting…"))
        else:
            self.service_state.set_label(tr("off – nothing is received"))
        folder = os.path.expanduser(self.cfg.get("receive_dir") or
                                    (dir_from_service(unit) if installed else None) or "~/Bluetooth")
        if folder != self.receive_dir:
            self.receive_dir = folder
            home = os.path.expanduser("~")
            shown = "~" + folder[len(home):] if folder.startswith(home + os.sep) else folder
            self.folder_label.set_label(shown)
            self.folder_label.set_tooltip_text(folder)
            self.watch_folder()
            self.list_received()

    def watch_folder(self):
        if self.monitor is not None:
            self.monitor.cancel()
        self.monitor = Gio.File.new_for_path(self.receive_dir).monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", self.on_folder_changed)

    def on_folder_changed(self, *_args):
        if not self.refresh_pending:  # many events per file: refresh once, a bit later
            self.refresh_pending = GLib.timeout_add(700, self.after_change)

    def after_change(self):
        self.refresh_pending = 0
        self.list_received()
        return False

    def list_received(self):
        while (row := self.received.get_row_at_index(0)) is not None:
            self.received.remove(row)
        try:
            entries = [e for e in os.scandir(self.receive_dir) if e.is_file()]
        except OSError:
            entries = []
        entries.sort(key=lambda e: e.stat().st_mtime, reverse=True)
        today = time.strftime("%Y-%m-%d")
        for e in entries[:RECENT]:
            st = e.stat()
            day = time.strftime("%Y-%m-%d", time.localtime(st.st_mtime))
            when = (tr("today") if day == today else
                    time.strftime("%d.%m.%Y" if LANG == "de" else "%Y-%m-%d",
                                  time.localtime(st.st_mtime)))
            when += time.strftime(" %H:%M", time.localtime(st.st_mtime))
            row = Gtk.ListBoxRow()
            row.path = e.path
            b = Gtk.Box(spacing=8, margin_top=6, margin_bottom=6, margin_start=8, margin_end=8)
            t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
            name = label(e.name)
            name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            t.append(name)
            t.append(label("%s · %s" % (when, human(st.st_size)), "dim-label"))
            b.append(t)
            button = Gtk.Button(label=tr("Open"), valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, p=e.path: self.open_path(p))
            b.append(button)
            row.set_child(b)
            self.received.append(row)

    def on_switch(self, _switch, state):
        if self.updating_switch:
            return False
        self.service_state.set_label(tr("starting…") if state else "")

        def finished(proc, result):
            try:
                proc.wait_check_finish(result)
            except GLib.Error as e:
                self.message_receive(tr("Could not switch the service: %s") % e.message)
            self.refresh_receive()
        proc = Gio.Subprocess.new(["systemctl", "--user", "start" if state else "stop",
                                   self.service()], Gio.SubprocessFlags.STDERR_SILENCE)
        proc.wait_check_async(None, finished)
        return True  # refresh_receive() shows the real state afterwards

    def message_receive(self, text):
        self.service_state.set_label(text)

    def open_path(self, path):
        if path and os.path.exists(path):
            Gtk.FileLauncher.new(Gio.File.new_for_path(path)).launch(self, None, None)

    def periodic(self):
        if self.get_visible():
            self.refresh_service()
        return True


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.window = None

    def do_activate(self):
        if self.window is None:
            self.window = Window(self)
        self.window.present()

    def do_open(self, files, _n, _hint):
        self.do_activate()
        self.window.add_files([f.get_path() for f in files])


def main(argv=None):
    global LANG
    argv = list(sys.argv if argv is None else argv)
    lang = None
    if "--lang" in argv:
        i = argv.index("--lang")
        lang = argv[i + 1] if i + 1 < len(argv) else None
        del argv[i:i + 2]
    if lang not in ("de", "en"):
        loc = locale.getlocale(locale.LC_MESSAGES)[0] if hasattr(locale, "LC_MESSAGES") else None
        loc = loc or os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG", "")
        lang = "de" if loc.startswith("de") else "en"
    LANG = lang
    return App().run(argv)


if __name__ == "__main__":
    locale.setlocale(locale.LC_ALL, "")
    sys.exit(main())
