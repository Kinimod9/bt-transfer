#!/usr/bin/env python3
"""Send files over Bluetooth on Linux (OBEX Object Push via BlueZ obexd).

    bt_send.py --list                       paired devices
    bt_send.py DEVICE FILE [FILE ...]       send, DEVICE = address or part of the name

The receiving phone usually asks to accept the file. Exit code 0 only if
every file was reported "complete" by obexd; 1 if a file failed or timed out;
2 on wrong usage.

Why not just a few `gdbus call` commands? obexd ends an OPP session as soon
as the D-Bus connection that created it closes. Each `gdbus call` is its own
connection, so SendFile on a session created by an earlier call fails with
UnknownObject. This script does everything over ONE connection and listens
for the transfer's status signals: obexd removes the transfer object right
after "complete" or "error", so polling alone cannot tell the two apart.

Needs: python3-gi (PyGObject), BlueZ with obexd, a session D-Bus, and a
device that is paired (and ideally trusted) with this computer.
"""
import argparse
import os
import sys

try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = GLib = None

OBEXD = "org.bluez.obex"
CLIENT = "/org/bluez/obex"
TRANSFER = "org.bluez.obex.Transfer1"
PROPS = "org.freedesktop.DBus.Properties"


def normalize_mac(text):
    """'aa-bb-cc-dd-ee-ff' or 'aa:bb:...' -> 'AA:BB:CC:DD:EE:FF', else None."""
    parts = text.strip().replace("-", ":").split(":")
    if len(parts) != 6 or not all(len(p) == 2 for p in parts):
        return None
    try:
        return ":".join("%02X" % int(p, 16) for p in parts)
    except ValueError:
        return None


def paired_devices():
    """[(address, name, connected)] of paired devices, from bluetoothd (system bus)."""
    system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    r = system.call_sync("org.bluez", "/", "org.freedesktop.DBus.ObjectManager",
                         "GetManagedObjects", None, None, Gio.DBusCallFlags.NONE, 5000, None)
    found = []
    for interfaces in r.unpack()[0].values():
        dev = interfaces.get("org.bluez.Device1")
        if dev and (dev.get("Paired") or dev.get("Bonded")):
            found.append((dev.get("Address", "?"), dev.get("Alias") or dev.get("Name") or "",
                          bool(dev.get("Connected"))))
    return sorted(found)


def find_device(text, devices):
    """Address for 'text': an address as given, or the one paired device whose
    name contains text (case ignored). Raises ValueError otherwise."""
    mac = normalize_mac(text)
    if mac:
        return mac
    exact = [d for d in devices if text.lower() == d[1].lower()]
    if len(exact) == 1:
        return exact[0][0]
    hits = [d for d in devices if text.lower() in d[1].lower()]
    if len(hits) == 1:
        return hits[0][0]
    if not hits:
        raise ValueError("no paired device matches %r (see --list)" % text)
    raise ValueError("%r matches several devices: %s" % (text, ", ".join(d[1] for d in hits)))


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


class Sender:
    """One OPP session to one device; sends files one after another."""

    def __init__(self, bus, mac, timeout, progress=5):
        self.bus = bus
        self.mac = mac
        self.timeout = timeout
        self.progress_every = progress
        self.session = None
        self.status = {}     # transfer path -> last status seen in a signal
        self.progress = {}   # transfer path -> bytes transferred
        self.current = None  # path we are waiting for
        self.obexd_lost = False
        self.loop = GLib.MainLoop()
        # Subscribe BEFORE SendFile, for every path: a quick transfer could
        # otherwise finish before we know its path.
        bus.signal_subscribe(OBEXD, PROPS, "PropertiesChanged", None, TRANSFER,
                             Gio.DBusSignalFlags.NONE, self._changed)
        bus.signal_subscribe(OBEXD, "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved",
                             "/", None, Gio.DBusSignalFlags.NONE, self._removed)

    def call(self, path, iface, method, args, reply, timeout_ms=30000):
        r = self.bus.call_sync(OBEXD, path, iface, method, args,
                               GLib.VariantType(reply) if reply else None,
                               Gio.DBusCallFlags.NONE, timeout_ms, None)
        return r.unpack() if reply else None

    def _changed(self, _conn, _sender, path, _iface, _signal, params):
        _, changed, _ = params.unpack()
        if "Transferred" in changed:
            self.progress[path] = changed["Transferred"]
        if "Status" in changed:
            self.status[path] = changed["Status"]
            if path == self.current and changed["Status"] in ("complete", "error"):
                self.loop.quit()

    def _removed(self, _conn, _sender, _path, _iface, _signal, params):
        path, interfaces = params.unpack()
        if path != self.current or TRANSFER not in interfaces:
            return
        if self.status.get(path) in ("complete", "error"):
            return  # already finished, loop already told to quit
        self.status[path] = "gone"

        def quit_later():  # a late status signal may still come
            if self.current == path:
                self.loop.quit()
            return False
        GLib.timeout_add(200, quit_later)

    def open(self):
        args = GLib.Variant("(sa{sv})", (self.mac, {"Target": GLib.Variant("s", "opp")}))
        self.session = self.call(CLIENT, "org.bluez.obex.Client1", "CreateSession", args, "(o)")[0]
        # obexd runs now (CreateSession started it). If it crashes, no status
        # signal will ever come: stop waiting instead of running into --timeout.
        Gio.bus_watch_name_on_connection(self.bus, OBEXD, Gio.BusNameWatcherFlags.NONE,
                                         None, self._obexd_gone)

    def _obexd_gone(self, _conn, _name):
        self.obexd_lost = True
        if self.current is not None:
            self.status.setdefault(self.current, "error")
            self.loop.quit()

    def close(self):
        if self.session:
            try:
                self.call(CLIENT, "org.bluez.obex.Client1", "RemoveSession",
                          GLib.Variant("(o)", (self.session,)), None, 5000)
            except GLib.Error:
                pass  # obexd also ends the session when we disconnect
            self.session = None

    def send(self, path):
        """Sends one file; returns 'complete', 'error', 'gone' or 'timeout'."""
        if self.obexd_lost:
            return "error (obexd has stopped)"
        transfer, props = self.call(self.session, "org.bluez.obex.ObjectPush1", "SendFile",
                                    GLib.Variant("(s)", (path,)), "(oa{sv})")
        self.current = transfer
        if "Status" in props and transfer not in self.status:
            self.status[transfer] = props["Status"]
        size = props.get("Size") or 0
        timed_out = []

        def too_long():
            timed_out.append(True)
            self.loop.quit()
            return False

        def show():
            done = self.progress.get(transfer)
            if done is not None and size:
                print("  %3d %%  %s of %s" % (100 * done // size, human(done), human(size)),
                      flush=True)
            return True

        if self.status.get(transfer) not in ("complete", "error"):
            timer = GLib.timeout_add_seconds(self.timeout, too_long)
            ticker = GLib.timeout_add_seconds(self.progress_every, show)
            self.loop.run()
            GLib.source_remove(ticker)
            if not timed_out:
                GLib.source_remove(timer)
        self.current = None
        result = self.status.get(transfer)
        if timed_out and result not in ("complete", "error"):
            try:
                self.call(transfer, TRANSFER, "Cancel", None, None, 5000)
            except GLib.Error:
                pass
            return "timeout"
        return result if result in ("complete", "error", "gone") else "error"


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Send files over Bluetooth (OBEX Object Push via BlueZ obexd).")
    p.add_argument("--list", action="store_true", help="show paired devices and exit")
    p.add_argument("--timeout", type=int, default=120, metavar="S",
                   help="seconds to wait per file, including the time to accept it "
                        "on the phone (default: %(default)s)")
    p.add_argument("--progress", type=int, default=5, metavar="S",
                   help="show progress every S seconds (default: %(default)s)")
    p.add_argument("device", nargs="?", help="Bluetooth address or part of the device name")
    p.add_argument("files", nargs="*", help="files to send")
    args = p.parse_args(argv)
    if not args.list and (not args.device or not args.files):
        p.error("give a device and at least one file (or --list)")
    if args.timeout < 1 or args.progress < 1:
        p.error("--timeout and --progress must be at least 1")
    return args


def main(argv=None):
    args = parse_args(argv)
    if Gio is None:
        sys.exit("PyGObject (python3-gi) is missing")
    try:
        devices = paired_devices()
    except GLib.Error as e:
        if args.list:
            sys.exit("cannot ask bluetoothd: %s" % e.message)
        devices = []
    if args.list:
        if not devices:
            print("no paired devices")
        for mac, name, connected in devices:
            print("%s  %s%s" % (mac, name, "  (connected)" if connected else ""))
        return 0

    files = []
    for f in args.files:
        if not os.path.isfile(f):
            print("not a file: %s" % f, file=sys.stderr)
            return 2
        files.append(os.path.abspath(f))
    try:
        mac = find_device(args.device, devices)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    sender = Sender(bus, mac, args.timeout, args.progress)
    failed = 0
    try:
        try:
            sender.open()
        except GLib.Error as e:
            print("cannot connect to %s: %s" % (mac, e.message), file=sys.stderr)
            print("(device switched on, in range and paired? first try often times out: "
                  "just run it again)", file=sys.stderr)
            return 1
        for i, f in enumerate(files, 1):
            try:
                size = os.path.getsize(f)
            except OSError as e:
                print("[%d/%d] %s: %s" % (i, len(files), f, e.strerror), flush=True)
                failed += 1
                continue
            print("[%d/%d] %s (%s) -> %s - accept it on the device"
                  % (i, len(files), os.path.basename(f), human(size), mac), flush=True)
            try:
                result = sender.send(f)
            except GLib.Error as e:
                result = "error (%s)" % e.message
            if result == "gone":
                result = "unknown (transfer ended without a final status - check the device)"
            print("  %s" % result, flush=True)
            if result != "complete":
                failed += 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 1
    finally:
        sender.close()
    if len(files) > 1:
        print("%d of %d sent" % (len(files) - failed, len(files)))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
