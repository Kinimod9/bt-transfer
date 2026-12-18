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
Needs GTK 4.12+, libadwaita 1.6+ (Ubuntu/Debian: gir1.2-adw-1) and PyGObject.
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
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bt_receive  # noqa: E402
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
    "No paired devices – pair your phone in the Bluetooth settings first.":
        "Keine gekoppelten Geräte – koppel dein Handy zuerst in den Bluetooth-Einstellungen.",
    "Cannot ask bluetoothd: %s": "bluetoothd antwortet nicht: %s",
    "Bluetooth settings": "Bluetooth-Einstellungen",
    "connected": "verbunden",
    "Drop files here": "Dateien hierher ziehen",
    "Then send them and accept them on the phone.": "Danach senden und am Handy annehmen.",
    "Choose files…": "Dateien auswählen…",
    "Files": "Dateien",
    "1 file · %s": "1 Datei · %s",
    "%d files · %s": "%d Dateien · %s",
    "Add…": "Hinzufügen…",
    "Clear list": "Liste leeren",
    "Cancel": "Abbrechen",
    "Remove": "Entfernen",
    "Send to %s": "An %s senden",
    "Tap “Accept” on the phone for each file.": "Am Handy bei jeder Datei auf „Annehmen“ tippen.",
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
    "On the phone: share a file → Bluetooth → choose this laptop.":
        "Am Handy: Datei teilen → Bluetooth → diesen Laptop wählen.",
    "Receiving service": "Empfangsdienst",
    "on – ready to receive": "an – empfangsbereit",
    "off – nothing is received": "aus – es wird nichts empfangen",
    "not set up (%s, see README)": "nicht eingerichtet (%s, siehe README)",
    "starting…": "startet…",
    "stopping…": "wird beendet…",
    "Folder": "Ordner",
    "Open folder": "Ordner öffnen",
    "Open": "Öffnen",
    "Show": "Anzeigen",
    "Nothing received yet.": "Noch nichts empfangen.",
    "Newest files": "Neueste Dateien",
    "Received: %s": "Empfangen: %s",
    "%d files received": "%d Dateien empfangen",
    "today": "heute",
    "Could not switch the service: %s": "Dienst ließ sich nicht schalten: %s",
    "Accept from all devices": "Von allen Geräten annehmen",
    "off – only paired devices (safer)": "aus – nur gekoppelte Geräte (sicherer)",
    "on – strangers nearby can send files too": "an – auch fremde Geräte in der Nähe können Dateien schicken",
    "always on (--any in the service)": "immer an (--any im Dienst)",
    "Could not save the setting: %s": "Einstellung ließ sich nicht speichern: %s",
}
LANG = "en"

# One calm colour family on every system: blue for actions and progress (Bluetooth blue, also
# with a red or orange system accent), green for success, red only for errors. Every rounded
# shape uses the same 12 px radius as libadwaita's cards and boxed lists.
# The dashed drop area and the file list light up in the accent colour while files are dragged over.
MARGIN_TOP = 18  # space below the header bar on both pages
CSS = """
:root { --accent-bg-color: #3584e4; --accent-fg-color: #ffffff;
        --accent-color: oklab(from var(--accent-bg-color) var(--standalone-color-oklab)); }
.drop-zone { border: 2px dashed alpha(currentColor, 0.2); border-radius: 12px; }
.bt-content:drop(active) .drop-zone { border-color: var(--accent-color);
    background-color: alpha(var(--accent-bg-color), 0.08); }
.bt-content:drop(active) .file-list { box-shadow: 0 0 0 2px var(--accent-color); }
"""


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


def service_args(unit):
    """The service's command line as a list ([] if unknown)."""
    _, out = systemctl("show", "-p", "ExecStart", "--value", unit)
    m = re.search(r"argv\[\]=([^;]*)", out)
    try:
        return shlex.split(m.group(1)) if m else []
    except ValueError:
        return []


def option(args, name):
    """Value of --name X / --name=X in args, or None."""
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return None


def dir_from_service(unit):
    """--dir of the service's command line, or None."""
    return option(service_args(unit), "--dir")


def save_any_device(path, on):
    """Writes {"accept_from_any_device": on} for bt_receive.py (other keys are kept)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.loads(f.read(65536))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    data["accept_from_any_device"] = bool(on)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(path + ".tmp", path)


def label(text="", *css, xalign=0.0, wrap=False):
    w = Gtk.Label(label=text, xalign=xalign, css_classes=list(css))
    w.set_wrap(wrap)
    return w


def icon(name, *css, size=0):
    w = Gtk.Image(icon_name=name, css_classes=list(css))
    if size:
        w.set_pixel_size(size)
    return w


def file_icon(path):
    """The file type's monochrome icon (photo, PDF, text …): calm, and red stays for errors."""
    ctype, _ = Gio.content_type_guess(path, None)
    w = Gtk.Image.new_from_gicon(Gio.content_type_get_symbolic_icon(ctype))
    w.set_pixel_size(24)
    w.add_css_class("dimmed")
    return w


def set_style(widget, css, choices=("success", "error", "accent", "dimmed")):
    for c in choices:
        widget.remove_css_class(c)
    if css:
        widget.add_css_class(css)


class SendRow:
    """One file in the send list: icon, name, size, status line, progress bar."""

    def __init__(self, path, on_remove):
        self.path = path
        self.done = False
        self.row = Gtk.ListBoxRow(activatable=False)
        box = Gtk.Box(spacing=12, margin_top=9, margin_bottom=9, margin_start=12, margin_end=8)
        box.append(file_icon(path))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True,
                       valign=Gtk.Align.CENTER)
        name = label(os.path.basename(path))
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        text.append(name)
        line = Gtk.Box(spacing=6)
        self.spinner = Adw.Spinner(visible=False)
        self.status = label(tr("ready"), "caption", "dimmed")
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        line.append(self.spinner)
        line.append(self.status)
        text.append(line)
        self.bar = Gtk.ProgressBar(visible=False, margin_top=3)
        text.append(self.bar)
        box.append(text)
        try:
            self.size = os.path.getsize(path)
        except OSError:
            self.size = 0
        box.append(label(human(self.size), "dimmed", "numeric"))
        self.remove = Gtk.Button(icon_name="window-close-symbolic", tooltip_text=tr("Remove"),
                                 valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        self.remove.connect("clicked", lambda _b: on_remove(self))
        box.append(self.remove)
        self.row.set_child(box)

    def show(self, text, fraction=None, css=None, detail=None):
        """css None = still running (fraction given) or waiting to start (no fraction)."""
        running = css is None and fraction is not None
        self.status.set_label(text)
        self.status.set_tooltip_text(detail)
        set_style(self.status, css or (None if running else "dimmed"))
        self.spinner.set_visible(running)
        self.bar.set_visible(running)
        if running:
            self.bar.set_fraction(max(0.0, min(1.0, fraction)))


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=tr("Bluetooth Files"), default_width=600,
                         default_height=640)
        self.set_size_request(420, 460)
        style = Gtk.CssProvider()
        style.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), style,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.cfg = load_config()
        self.devices = []
        self.rows = []
        self.proc = None
        self.current = None
        self.cancelled = False
        self.errors = []
        self.message_kind = None
        self.updating_switch = False
        self.switching = False
        self.monitor = None
        self.refresh_pending = 0
        self.receive_dir = None
        self.seen = None  # received files already listed (None: folder not listed yet)
        self.news = None  # toast about newly received files

        self.views = Adw.ViewStack()
        self.views.add_titled_with_icon(self.build_send(), "send", tr("Send"), "document-send-symbolic")
        self.receive_page = self.views.add_titled_with_icon(self.build_receive(), "receive",
                                                            tr("Receive"), "folder-download-symbolic")
        self.views.connect("notify::visible-child-name", self.on_view_changed)
        main = Adw.ToolbarView(content=self.views)
        main.add_top_bar(Adw.HeaderBar(title_widget=Adw.ViewSwitcher(
            stack=self.views, policy=Adw.ViewSwitcherPolicy.WIDE)))
        self.toasts = Adw.ToastOverlay(child=main, css_classes=["bt-content"])
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        self.toasts.add_controller(drop)  # files can be dropped anywhere in the window
        self.set_content(self.toasts)

        self.load_devices()
        self.refresh_receive()
        self.update_buttons()
        GLib.timeout_add_seconds(5, self.periodic)

    def show_receive(self):
        self.views.set_visible_child_name("receive")

    def on_view_changed(self, *_args):
        if self.views.get_visible_child_name() == "receive":
            self.receive_page.set_needs_attention(False)
            self.receive_page.set_badge_number(0)
            if self.news is not None:
                self.news.dismiss()  # the list shows them now
                self.news = None

    def toast(self, text, button=None, action=None):
        t = Adw.Toast(title=text, use_markup=False, timeout=6)
        if button:
            t.set_button_label(button)
            t.connect("button-clicked", lambda _t: action())
        self.toasts.add_toast(t)
        return t

    # ------------------------------------------------------------ send page
    def build_send(self):
        # 1. device
        self.device_row = Adw.ComboRow(title=tr("Device"), factory=self.device_factory())
        self.device_row.add_prefix(icon("phone-symbolic"))
        self.device_row.connect("notify::selected", lambda *_a: self.update_buttons())
        self.device_note = Adw.ActionRow(use_markup=False, visible=False)
        self.device_note.add_prefix(icon("dialog-warning-symbolic", "warning"))
        settings = Gtk.Button(label=tr("Bluetooth settings"), valign=Gtk.Align.CENTER)
        settings.connect("clicked", lambda _b: self.spawn(["gnome-control-center", "bluetooth"]))
        self.device_note.add_suffix(settings)
        devices = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        devices.append(self.device_row)
        devices.append(self.device_note)

        # 2. files: an inviting drop area while the list is empty, the list afterwards
        self.choose_big = Gtk.Button(label=tr("Choose files…"), halign=Gtk.Align.CENTER,
                                     css_classes=["pill", "suggested-action"])
        self.choose_big.connect("clicked", self.on_choose)
        empty = Adw.StatusPage(icon_name="document-send-symbolic", title=tr("Drop files here"),
                               description=tr("Then send them and accept them on the phone."),
                               child=self.choose_big, hexpand=True, vexpand=True,
                               css_classes=["compact"])
        zone = Gtk.Box(css_classes=["drop-zone"], margin_top=18, margin_bottom=18)
        zone.append(empty)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                css_classes=["boxed-list", "file-list"])
        self.files_group = Adw.PreferencesGroup(title=tr("Files"), margin_top=24, margin_bottom=18)
        tools = Gtk.Box(spacing=4)
        self.choose = Gtk.Button(child=Adw.ButtonContent(icon_name="list-add-symbolic", label=tr("Add…")),
                                 tooltip_text=tr("Choose files…"), css_classes=["flat"])
        self.choose.connect("clicked", self.on_choose)
        self.clear = Gtk.Button(icon_name="edit-clear-all-symbolic", tooltip_text=tr("Clear list"),
                                css_classes=["flat"])
        self.clear.connect("clicked", lambda _b: self.clear_list())
        tools.append(self.choose)
        tools.append(self.clear)
        self.files_group.set_header_suffix(tools)
        self.files_group.add(self.list)

        self.files_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.files_stack.add_named(clamped(zone), "empty")
        self.files_stack.add_named(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                      child=clamped(self.files_group)), "list")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(clamped(devices, margin_top=MARGIN_TOP))
        body.append(self.files_stack)

        # 3. send – the bar appears as soon as there are files
        self.spinner = Adw.Spinner(visible=False)
        self.result_icon = Gtk.Image(visible=False)
        self.message = label("", wrap=True)
        self.hint = label(tr("Tap “Accept” on the phone for each file."), "dimmed", wrap=True)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        texts.append(self.message)
        texts.append(self.hint)
        self.cancel = Gtk.Button(label=tr("Cancel"), valign=Gtk.Align.CENTER, visible=False,
                                 css_classes=["pill"])
        self.cancel.connect("clicked", self.on_cancel)
        self.send_label = Adw.ButtonContent(icon_name="document-send-symbolic", label=tr("Send"))
        self.send = Gtk.Button(child=self.send_label, valign=Gtk.Align.CENTER,
                               css_classes=["pill", "suggested-action"])
        self.send.connect("clicked", self.on_send)
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=12)
        for w in (self.spinner, self.result_icon, texts, self.cancel, self.send):
            bar.append(w)
        self.send_view = Adw.ToolbarView(content=body, bottom_bar_style=Adw.ToolbarStyle.RAISED_BORDER,
                                         reveal_bottom_bars=False)
        self.send_view.add_bottom_bar(clamped(bar))
        return self.send_view

    def load_devices(self):
        """Paired devices into the chooser; again every few seconds, so a newly paired phone appears."""
        try:
            devices = bt_send.paired_devices()
            problem = None if devices else tr(
                "No paired devices – pair your phone in the Bluetooth settings first.")
        except GLib.Error as e:
            devices, problem = [], tr("Cannot ask bluetoothd: %s") % e.message
        if devices == self.devices and self.device_row.get_model() is not None:
            return  # unchanged: keep the list (and an open popup) as it is
        keep = self.selected_mac() or self.cfg.get("device")
        self.devices = devices
        macs = [d[0] for d in devices]
        self.device_row.set_model(Gtk.StringList.new(macs))  # shown by device_factory()
        if keep in macs:
            self.device_row.set_selected(macs.index(keep))
        self.device_row.set_visible(bool(devices))
        self.device_note.set_title(problem or "")
        self.device_note.set_visible(bool(problem))
        self.update_buttons()

    def device_factory(self):
        """Device name plus a small 'connected' tag (the built-in display cuts names at 20 letters)."""
        def setup(_f, item):
            box = Gtk.Box(spacing=8)
            name = label()
            name.set_ellipsize(Pango.EllipsizeMode.END)
            box.append(name)
            box.append(label(tr("connected"), "caption", "success"))
            item.set_child(box)

        def bind(_f, item):
            mac = item.get_item().get_string()
            name, conn = next(((n, c) for m, n, c in self.devices if m == mac), (mac, False))
            item.get_child().get_first_child().set_label(name or mac)
            item.get_child().get_last_child().set_visible(conn)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", setup)
        factory.connect("bind", bind)
        return factory

    def selected_device(self):
        i = self.device_row.get_selected()
        return self.devices[i] if 0 <= i < len(self.devices) else None

    def selected_mac(self):
        d = self.selected_device()
        return d[0] if d else None

    def add_files(self, paths):
        known = {r.path for r in self.rows}
        for p in paths:
            if p and os.path.isfile(p) and p not in known:
                r = SendRow(p, self.remove_row)
                self.rows.append(r)
                self.list.append(r.row)
                known.add(p)
        self.set_message("")
        self.update_buttons()

    def remove_row(self, r):
        if self.proc is None:
            self.rows.remove(r)
            self.list.remove(r.row)
            self.update_buttons()

    def clear_list(self):
        for r in list(self.rows):
            self.remove_row(r)
        self.set_message("")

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
        self.views.set_visible_child_name("send")
        self.add_files([f.get_path() for f in value.get_files()])
        return True

    def update_buttons(self):
        busy = self.proc is not None
        device = self.selected_device()
        self.send.set_sensitive(not busy and bool(self.rows) and device is not None)
        self.send_label.set_label(tr("Send to %s") % (device[1] or device[0])
                                  if device and self.rows else tr("Send"))
        self.choose.set_sensitive(not busy)
        self.choose_big.set_sensitive(not busy)
        self.clear.set_sensitive(not busy and bool(self.rows))
        self.device_row.set_sensitive(not busy)
        self.cancel.set_visible(busy)
        self.send.set_visible(not busy)  # one button at a time: Cancel while sending
        self.spinner.set_visible(busy)
        for r in self.rows:
            r.remove.set_sensitive(not busy)
        self.files_stack.set_visible_child_name("list" if self.rows else "empty")
        self.send_view.set_reveal_bottom_bars(bool(self.rows) or busy)
        n, total = len(self.rows), sum(r.size for r in self.rows)
        self.files_group.set_description(tr("1 file · %s") % human(total) if n == 1 else
                                         tr("%d files · %s") % (n, human(total)))
        self.on_message_changed()

    def set_message(self, text, kind=None):
        """Overall result below the list; kind: 'success', 'error' or 'dimmed'."""
        self.message_kind = kind
        set_style(self.message, kind)
        self.message.set_label(text)
        self.on_message_changed()

    def on_message_changed(self):
        text = self.message.get_label()
        kind = self.message_kind if text else None
        self.message.set_visible(bool(text))
        self.hint.set_visible(not text and bool(self.rows))
        self.result_icon.set_visible(kind in ("success", "error"))
        if kind in ("success", "error"):
            self.result_icon.set_from_icon_name("object-select-symbolic" if kind == "success"
                                                else "dialog-warning-symbolic")
            set_style(self.result_icon, kind)

    def on_send(self, _button):
        device = self.selected_device()
        if device is None or not self.rows or self.proc is not None:
            return
        mac = device[0]
        self.cfg["device"] = mac
        save_config(self.cfg)
        for r in self.rows:
            r.done = False
            r.show(tr("ready"))
        self.current, self.cancelled = None, False
        self.set_message(tr("Connecting to %s …") % (device[1] or mac), "dimmed")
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
                self.set_message("")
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
            text, kind = tr("Cancelled."), "dimmed"
        elif code == 0:
            text, kind = tr("All files sent."), "success"
        else:
            text, kind = tr("Not all files were sent."), "error"
        if self.errors and not self.cancelled:
            text += "\n" + "\n".join(self.errors[-3:])
        self.set_message(text, kind)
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

    # ------------------------------------------------------------ receive page
    def build_receive(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_bottom=MARGIN_TOP)  # as "Send"
        service = Adw.PreferencesGroup(
            description=tr("On the phone: share a file → Bluetooth → choose this laptop."))
        self.switch = Adw.SwitchRow(title=tr("Receiving service"))
        self.service_icon = icon("bluetooth-disabled-symbolic")
        self.switch.add_prefix(self.service_icon)
        self.switch.connect("notify::active", self.on_switch)
        service.add(self.switch)
        folder = Adw.ActionRow(title=tr("Folder"))
        folder.add_prefix(icon("folder-symbolic"))
        self.folder_label = label("", "dimmed")
        self.folder_label.set_ellipsize(Pango.EllipsizeMode.START)
        folder.add_suffix(self.folder_label)
        opener = Gtk.Button(label=tr("Open"), tooltip_text=tr("Open folder"), valign=Gtk.Align.CENTER)
        opener.connect("clicked", lambda _b: self.open_path(self.receive_dir))
        folder.add_suffix(opener)
        folder.set_activatable_widget(opener)
        service.add(folder)
        # "Accept from all devices": only for bt_receive.py services (it reads the settings file)
        self.any_row = Adw.SwitchRow(title=tr("Accept from all devices"), visible=False)
        self.any_icon = icon("security-high-symbolic")
        self.any_row.add_prefix(self.any_icon)
        self.any_row.connect("notify::active", self.on_any_switch)
        self.settings_path = bt_receive.SETTINGS
        service.add(self.any_row)
        page.append(service)

        files = Adw.PreferencesGroup(title=tr("Newest files"))
        self.received = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=30, margin_bottom=30)
        empty.append(icon("folder-download-symbolic", "dimmed", size=48))
        empty.append(label(tr("Nothing received yet."), "dimmed", xalign=0.5))
        self.received.set_placeholder(empty)
        self.received.connect("row-activated", lambda _l, row: self.open_path(row.path))
        files.add(self.received)
        page.append(files)
        return Gtk.ScrolledWindow(child=clamped(page, margin_top=MARGIN_TOP),
                                  hscrollbar_policy=Gtk.PolicyType.NEVER)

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
        self.switch.set_sensitive(installed)
        self.updating_switch = False
        if not installed:
            self.switch.set_subtitle(tr("not set up (%s, see README)") % unit)
        elif state == "active":
            self.switch.set_subtitle(tr("on – ready to receive"))
        elif state in ("activating", "reloading"):
            self.switch.set_subtitle(tr("starting…"))
        else:
            self.switch.set_subtitle(tr("off – nothing is received"))
        self.service_icon.set_from_icon_name("bluetooth-active-symbolic" if state == "active"
                                             else "bluetooth-disabled-symbolic")
        set_style(self.service_icon, "accent" if state == "active" else None)
        args = service_args(unit) if installed else []
        self.show_any_setting(args)
        folder = os.path.expanduser(self.cfg.get("receive_dir") or option(args, "--dir") or "~/Bluetooth")
        if folder != self.receive_dir:
            self.receive_dir = folder
            home = os.path.expanduser("~")
            shown = "~" + folder[len(home):] if folder.startswith(home + os.sep) else folder
            self.folder_label.set_label(shown)
            self.folder_label.set_tooltip_text(folder)
            self.seen = None
            self.watch_folder()
            self.list_received()

    def show_any_setting(self, args):
        """Switch 'accept from all devices' as the service will see it."""
        uses_receiver = any(os.path.basename(a) == "bt_receive.py" for a in args)
        self.any_row.set_visible(uses_receiver)
        if not uses_receiver:
            return
        self.settings_path = os.path.expanduser(option(args, "--settings") or bt_receive.SETTINGS)
        fixed = "--any" in args
        on = fixed or bt_receive.any_device_setting(self.settings_path)
        self.updating_switch = True
        self.any_row.set_active(on)
        self.any_row.set_sensitive(not fixed)
        self.updating_switch = False
        self.any_row.set_subtitle(tr("always on (--any in the service)") if fixed else
                                  tr("on – strangers nearby can send files too") if on else
                                  tr("off – only paired devices (safer)"))
        self.any_icon.set_from_icon_name("security-low-symbolic" if on else "security-high-symbolic")
        set_style(self.any_icon, "warning" if on else None, choices=("warning",))

    def on_any_switch(self, row, _pspec):
        if self.updating_switch:
            return
        try:
            save_any_device(self.settings_path, row.get_active())
        except OSError as e:
            self.toast(tr("Could not save the setting: %s") % e.strerror)
        self.refresh_service()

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
        entries = entries[:RECENT]
        today = time.strftime("%Y-%m-%d")
        for e in entries:
            st = e.stat()
            day = time.strftime("%Y-%m-%d", time.localtime(st.st_mtime))
            when = (tr("today") if day == today else
                    time.strftime("%d.%m.%Y" if LANG == "de" else "%Y-%m-%d",
                                  time.localtime(st.st_mtime)))
            when += time.strftime(" %H:%M", time.localtime(st.st_mtime))
            row = Adw.ActionRow(title=e.name, subtitle="%s · %s" % (when, human(st.st_size)),
                                use_markup=False, activatable=True, title_lines=1, subtitle_lines=1)
            row.path = e.path
            row.add_prefix(file_icon(e.path))
            button = Gtk.Button(label=tr("Open"), valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, p=e.path: self.open_path(p))
            row.add_suffix(button)
            self.received.append(row)
        self.announce([e.path for e in entries])

    def announce(self, paths):
        """Toast and a badge on the Receive tab for files that arrived while it is not shown."""
        new = [p for p in paths if self.seen is not None and p not in self.seen]
        self.seen = set(paths) | (self.seen or set())
        if not new or self.views.get_visible_child_name() == "receive":
            return
        self.receive_page.set_needs_attention(True)
        self.receive_page.set_badge_number(self.receive_page.get_badge_number() + len(new))
        if len(new) == 1:
            self.news = self.toast(tr("Received: %s") % os.path.basename(new[0]), tr("Open"),
                                   lambda p=new[0]: self.open_path(p))
        else:
            self.news = self.toast(tr("%d files received") % len(new), tr("Show"), self.show_receive)

    def on_switch(self, row, _pspec):
        if self.updating_switch:
            return
        start = row.get_active()
        row.set_subtitle(tr("starting…") if start else tr("stopping…"))
        row.set_sensitive(False)
        self.switching = True

        def finished(proc, result):
            self.switching = False
            try:
                proc.wait_check_finish(result)
            except GLib.Error as e:
                self.toast(tr("Could not switch the service: %s") % e.message)
            self.refresh_receive()
        try:
            proc = Gio.Subprocess.new(["systemctl", "--user", "start" if start else "stop",
                                       self.service()], Gio.SubprocessFlags.STDERR_SILENCE)
            proc.wait_check_async(None, finished)
        except GLib.Error as e:
            self.switching = False
            self.toast(tr("Could not switch the service: %s") % e.message)
            self.refresh_receive()

    def open_path(self, path):
        if path and os.path.exists(path):
            Gtk.FileLauncher.new(Gio.File.new_for_path(path)).launch(self, None, None)

    def spawn(self, argv):
        try:
            Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE)
        except GLib.Error as e:
            self.toast(e.message)

    def periodic(self):
        if self.get_visible():
            if not self.switching:
                self.refresh_service()
            if self.proc is None:
                self.load_devices()
        return True


def clamped(child, margin_top=0):
    """Child centred with the usual libadwaita width limit and side margins."""
    return Adw.Clamp(maximum_size=600, tightening_threshold=400, child=child, margin_top=margin_top,
                     margin_start=12, margin_end=12)


class App(Adw.Application):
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
