#!/usr/bin/env python3
"""Receive files over Bluetooth on Linux (OBEX Object Push via BlueZ obexd).

Without an agent, obexd rejects EVERY incoming file: the phone just reports
"failed" and nothing happens on the computer. This script registers as the
obexd agent on the session bus, accepts pushes and moves each finished file
from obexd's cache directory (~/.cache/obexd) to a folder of your choice
(default ~/Bluetooth).

By default only files from PAIRED devices are accepted (checked via bluetoothd
on the system bus). Use --allow to accept only the devices you name instead,
or --any to accept from every device that can connect. --any can also be switched
on and off while running, through a settings file (--settings, default
~/.config/bt-transfer/receive.json: {"accept_from_any_device": true}); the window
bt_transfer_gui.py has a switch for it. This is a filter, not
authentication: BlueZ runs Object Push without authentication, so the sender
address is not proven (see README, Security Notes).

Details that matter (BlueZ 5.85, obexd sources):
  * obexd creates ONE transfer object per connection and reuses it for every
    file of that connection (plugins/opp.c). Each AuthorizePush of a batch
    comes with the SAME object path, and "complete" is visible only until the
    next file starts (well under a second). When obexd asks for the next file
    on a path, the previous one is already closed and is stored right away.
  * Nothing is overwritten silently. If the name exists in the target folder:
    same content (SHA-256) -> just reported; different content -> _2, _3 ...
    In the cache, a new file also gets its own name if an older file with
    that name is still lying there (obexd would truncate it otherwise).
  * Safety net: a file in the cache that belongs to no running transfer and
    has not changed for 15 s is stored as well (output RECOVERED). Files that
    are still being written are never touched.
  * obexd keeps the agent registration only in memory. If obexd restarts, it
    would reject every file. So the script watches the bus name
    org.bluez.obex: when it vanishes, open files are still stored and the
    script exits (code 1). Run it as a systemd user service with
    Restart=always (see bt-receive.service) and it registers again.

Output (journalctl --user -u bt-receive when run as a service):
  ACCEPT: <name>                    obexd may receive the file
  DONE: <name> (<n> bytes)          file is in the target folder
  RECOVERED: <name> (<n> bytes)     was left in the cache, stored now
  REJECT: <device> ...              sender not allowed, push refused
  ERROR: ...                        something went wrong, the file is kept

Usage:  bt_receive.py [--dir DIR] [--allow MAC ...] [--any] [--settings FILE] [--cache-dir DIR]
Needs:  python3-gi (PyGObject), BlueZ with obexd (package bluez-obexd on some
        distributions), a session D-Bus.
"""
import argparse
import dataclasses
import errno
import hashlib
import json
import os
import shutil
import sys
import time

try:
    from gi.repository import Gio, GLib
except ImportError:  # lets the core logic be tested without PyGObject
    Gio = GLib = None

TARGET = os.path.expanduser("~/Bluetooth")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "obexd")
# {"accept_from_any_device": true} here = like --any; read for every push, so a change
# (e.g. by the switch in bt_transfer_gui.py) applies without a restart.
SETTINGS = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                        "bt-transfer", "receive.json")
SETTLE_TIME = 15.0    # a left-over file must be unchanged this long
RETRY_AFTER = 300.0   # after a failure to store a file, try again in 5 min
FINAL = ("complete", "error")

OBEXD = "org.bluez.obex"
TRANSFER = "org.bluez.obex.Transfer1"
AGENT_PATH = "/org/bttransfer/obexagent"
REJECTED = "org.bluez.obex.Error.Rejected"  # the ONLY error that makes obexd refuse
EXIT_OTHER_AGENT = 3                         # another agent is registered with obexd
XML = """
<node>
  <interface name='org.bluez.obex.Agent1'>
    <method name='Release'/>
    <method name='AuthorizePush'>
      <arg type='o' name='transfer' direction='in'/>
      <arg type='s' name='name' direction='out'/>
    </method>
    <method name='Cancel'/>
  </interface>
</node>
"""


# ---------------------------------------------------------------- helpers

def safe_name(name):
    """Only a file name, never a path (obexd checks this too, twice is better)."""
    name = os.path.basename(str(name or "")).replace("\0", "")
    return name if name not in ("", ".", "..") else "file"


def name_variants(name, limit=9999):
    """photo.jpg, photo_2.jpg, photo_3.jpg ... (suffix before the extension)."""
    yield name
    stem, ext = os.path.splitext(name)
    for n in range(2, limit + 1):
        yield "%s_%d%s" % (stem, n, ext)


def sha256_of(path):
    """SHA-256 of the file, read in chunks (large videos need little memory)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def move_no_clobber(src, dst):
    """Moves src to dst. False if dst already exists.

    os.link creates the new name only if it is free -- unlike
    shutil.move/os.rename, which silently replace an existing file."""
    try:
        os.link(src, dst)
    except FileExistsError:
        return False
    except OSError as err:
        if err.errno not in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.EOPNOTSUPP):
            raise
        # target on another file system: copy, "x" = never overwrite
        try:
            out = open(dst, "xb")
        except FileExistsError:
            return False
        try:
            with out, open(src, "rb") as inp:
                shutil.copyfileobj(inp, out, 1 << 20)
            shutil.copystat(src, dst)
        except BaseException:
            os.unlink(dst)  # never leave half a copy behind
            raise
    os.unlink(src)
    return True


# ---------------------------------------------------------------- core logic

@dataclasses.dataclass
class Transfer:
    """An accepted file, as long as it has not been stored yet."""
    name: str                    # name sent by the phone, used in the target folder
    cache_name: str              # name in the cache (usually the same)
    size: int | None = None      # announced size in bytes, if known
    seen_active: bool = False    # obexd already reported "active" for THIS file
    final_count: int = 0         # "complete"/"error" seen this many times in a row


class Receiver:
    """Tracks transfers and stores finished files -- without D-Bus.

    'obex' answers the questions to obexd (ObexDBus in the service, a fake
    in tests):
      obex.properties(path) -> dict (Name, Size, Status ...) or None
      obex.transfers()      -> {path: dict} of all transfer objects;
                               {} if obexd is not running;
                               None if obexd does not answer right now
    """

    def __init__(self, cache, target, obex, log=None, clock=time.monotonic,
                 settle_time=SETTLE_TIME):
        self.cache = cache
        self.target = target
        self.obex = obex
        self.log = log or (lambda text: print(text, flush=True))
        self.clock = clock
        self.settle_time = settle_time
        self.pending = {}  # D-Bus path -> Transfer (at most one per path)
        self.watched = {}  # file in the cache -> (state, unchanged since)

    # --- obexd asks: may the file come? (AuthorizePush)
    def accept(self, path):
        """Returns the name under which obexd creates the file in the cache."""
        previous = self.pending.pop(path, None)
        if previous is not None:
            # same path = same connection: obexd has already closed the
            # previous file before it asks for the next one.
            self.finish(previous)
        props = self.obex.properties(path) or {}
        name = safe_name(props.get("Name"))
        cache_name = self.free_cache_name(name)
        self.pending[path] = Transfer(name, cache_name, props.get("Size"))
        if cache_name == name:
            self.log("ACCEPT: %s" % name)
        else:
            self.log("ACCEPT: %s (in the cache as %s, an older %s is still there)"
                     % (name, cache_name, name))
        return cache_name

    def free_cache_name(self, name):
        """obexd opens with O_TRUNC -- a left-over file of the same name would
        end up empty. So take a name that does not exist there yet."""
        taken = {t.cache_name for t in self.pending.values()}
        for candidate in name_variants(name):
            if candidate not in taken and not os.path.lexists(os.path.join(self.cache, candidate)):
                return candidate
        stem, ext = os.path.splitext(name)  # all 9999 taken: timestamp as suffix
        return "%s_%d%s" % (stem, time.time_ns(), ext)

    # --- every second
    def poll(self):
        """Store finished transfers, then run the safety net."""
        if not self.pending:
            self.sweep()
            return True
        transfers = self.obex.transfers()
        if transfers is None:
            return True  # obexd does not answer -> decide nothing this time
        for path, t in list(self.pending.items()):
            if self.is_done(t, transfers.get(path)):
                del self.pending[path]
                self.finish(t)
        self.sweep(transfers)
        return True

    def is_done(self, t, props):
        """Is the file of t finished? props = current properties of its path or None.

        If the next file is already coming on that path, accept() handles it:
        the AuthorizePush for it stores the previous file before obexd starts."""
        if props is None:
            return True  # object gone = connection closed, obexd closed the file
        status = props.get("Status")
        if status == "active":
            t.seen_active = True
            t.final_count = 0
            return False
        if status in FINAL:
            # Right after AuthorizePush the path still shows the status of the
            # PREVIOUS file (obexd sets "active" only after our answer). So
            # "complete" counts only if this file was "active" already or the
            # status stays like this twice in a row (>= 1 s).
            t.final_count += 1
            return t.seen_active or t.final_count >= 2
        t.final_count = 0  # "queued": obexd is still waiting
        return False

    def finish(self, t):
        """Store a finished file and report DONE. Never raises: on an error the
        file stays in the cache and the safety net tries again later."""
        path = os.path.join(self.cache, t.cache_name)
        try:
            if not os.path.isfile(path):
                # obexd deletes aborted files of known size itself
                self.log("DONE: %s  file not found (transfer aborted?)" % t.name)
                return
            self.store(path, t.name, "DONE", t.size)
        except Exception as err:
            self.log("ERROR: %s not stored (%s), kept in the cache" % (t.name, err))

    def store(self, path, name, kind, expected=None, note=""):
        """Puts path into the target folder as 'name' without overwriting anything,
        and reports it. Returns the name in the target folder."""
        os.makedirs(self.target, exist_ok=True)
        size = os.path.getsize(path)
        if expected is not None and expected != size:
            note = " INCOMPLETE? (announced %d bytes)" % expected
        own_hash = None
        for candidate in name_variants(name):
            dst = os.path.join(self.target, candidate)
            if not os.path.lexists(dst):
                if move_no_clobber(path, dst):
                    suffix = "" if candidate == name else \
                        " -> stored as %s (%s exists with different content)" % (candidate, name)
                    self.log("%s: %s (%d bytes)%s%s" % (kind, name, size, note, suffix))
                    return candidate
                continue  # was created just now -> next name
            if os.path.islink(dst) or not os.path.isfile(dst) or os.path.getsize(dst) != size:
                continue
            if own_hash is None:
                own_hash = sha256_of(path)
            if sha256_of(dst) == own_hash:
                os.unlink(path)  # exactly this content is already in the target
                self.log("%s: %s (%d bytes) - same content already there as %s "
                         "(SHA-256 %s...), not stored twice"
                         % (kind, name, size, candidate, own_hash[:16]))
                return candidate
        raise RuntimeError("no free name for %s in the target folder" % name)

    def sweep(self, transfers=None):
        """Recovers files that were left behind in the cache.

        Only a file is touched that (1) belongs to no pending transfer, (2) has
        been unchanged (size, timestamps, inode) for at least 'settle_time'
        seconds and (3) is not used by any transfer object in obexd. If obexd
        does not answer, nothing is touched."""
        now = self.clock()
        ours = {t.cache_name for t in self.pending.values()}
        try:
            entries = list(os.scandir(self.cache))
        except FileNotFoundError:
            entries = []
        ripe, present = [], set()
        for d in entries:
            if d.name in ours or not d.is_file(follow_symlinks=False):
                continue
            st = d.stat(follow_symlinks=False)
            state = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            present.add(d.name)
            seen = self.watched.get(d.name)
            if seen is None or seen[0] != state:
                self.watched[d.name] = (state, now)  # new or changed: restart clock
            elif now - seen[1] >= self.settle_time:
                ripe.append(d.name)
        for name in list(self.watched):
            if name not in present:
                del self.watched[name]
        if not ripe:
            return
        if transfers is None:
            transfers = self.obex.transfers()
        if transfers is None:
            return  # obexd does not answer: better later
        busy = set()
        for props in transfers.values():
            for value in (props.get("Name"), props.get("Filename")):
                if value:
                    busy.add(os.path.basename(value))
        for name in ripe:
            if name in busy:
                continue
            try:
                # size unknown: it may also be an aborted partial file
                self.store(os.path.join(self.cache, name), name, "RECOVERED",
                           note=" - unknown whether complete")
                del self.watched[name]
            except Exception as err:
                self.log("ERROR: %s kept in the cache (%s), next try in %d s"
                         % (name, err, RETRY_AFTER))
                state, _ = self.watched[name]
                self.watched[name] = (state, now + RETRY_AFTER - self.settle_time)


def name_for_push(receiver, path):
    """Answer to AuthorizePush. Accepts even on an error -- the safety net
    then picks the file up from the cache later."""
    try:
        return receiver.accept(path)
    except Exception as err:
        cache_name = "received_%d" % time.time_ns()
        receiver.log("ERROR while accepting (%r), accepting as %s" % (err, cache_name))
        return cache_name


def tick(receiver):
    """Once-a-second check for GLib. ALWAYS returns True: if the callback raises
    or returns False, GLib removes the timer."""
    try:
        receiver.poll()
    except Exception as err:
        receiver.log("ERROR in the periodic check: %r" % err)
    return True


def obexd_gone(receiver, loop):
    """obexd has left the bus (stopped or crashed). A new obexd does not know
    our agent and rejects every file. So: store open files (obexd no longer
    writes, the query reports "not running") and quit the main loop -- systemd
    restarts the service."""
    tick(receiver)
    receiver.log("obexd has stopped - agent registration lost. Exiting, "
                 "the service restarts and registers again.")
    loop.quit()


# ---------------------------------------------------------------- D-Bus

class ObexDBus:
    """Asks obexd over the session bus (only in the service, replaced in tests)."""

    def __init__(self, bus):
        self.bus = bus

    def properties(self, path):
        try:
            r = self.bus.call_sync(OBEXD, path, "org.freedesktop.DBus.Properties", "GetAll",
                                   GLib.Variant("(s)", (TRANSFER,)), None,
                                   Gio.DBusCallFlags.NONE, 5000, None)
            return r.unpack()[0]
        except GLib.Error:
            return None

    def transfers(self):
        try:
            r = self.bus.call_sync(OBEXD, "/", "org.freedesktop.DBus.ObjectManager",
                                   "GetManagedObjects", None, None,
                                   Gio.DBusCallFlags.NO_AUTO_START, 5000, None)
        except GLib.Error as err:
            kind = Gio.DBusError.get_remote_error(err) or ""
            if kind.endswith((".ServiceUnknown", ".NameHasNoOwner")):
                return {}  # obexd is not running: no transfer can write anymore
            return None    # no reliable answer (e.g. timeout)
        objects = r.unpack()[0]
        return {path: s[TRANSFER] for path, s in objects.items() if TRANSFER in s}


# ---------------------------------------------------------------- sender check

def normalize_mac(text):
    """'aa-bb-cc-dd-ee-ff' or 'aa:bb:...' -> 'AA:BB:CC:DD:EE:FF', else None."""
    parts = text.strip().replace("-", ":").split(":")
    if len(parts) != 6 or not all(len(p) == 2 for p in parts):
        return None
    try:
        return ":".join("%02X" % int(p, 16) for p in parts)
    except ValueError:
        return None


def sender_of(bus, transfer_path):
    """Bluetooth address of the device that pushes, or None if unknown.
    Transfer1.Session -> Session1.Destination (obexd src/manager.c)."""
    try:
        r = bus.call_sync(OBEXD, transfer_path, "org.freedesktop.DBus.Properties", "Get",
                          GLib.Variant("(ss)", (TRANSFER, "Session")), None,
                          Gio.DBusCallFlags.NONE, 5000, None)
        session = r.unpack()[0]
        r = bus.call_sync(OBEXD, session, "org.freedesktop.DBus.Properties", "Get",
                          GLib.Variant("(ss)", ("org.bluez.obex.Session1", "Destination")), None,
                          Gio.DBusCallFlags.NONE, 5000, None)
        return normalize_mac(r.unpack()[0])
    except GLib.Error:
        return None


def paired_devices():
    """Addresses of all paired devices known to bluetoothd (system bus).
    None if bluetoothd cannot be asked."""
    try:
        system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        r = system.call_sync("org.bluez", "/", "org.freedesktop.DBus.ObjectManager",
                             "GetManagedObjects", None, None, Gio.DBusCallFlags.NONE, 5000, None)
    except GLib.Error:
        return None
    found = set()
    for interfaces in r.unpack()[0].values():
        dev = interfaces.get("org.bluez.Device1")
        if dev and (dev.get("Paired") or dev.get("Bonded")):
            mac = normalize_mac(dev.get("Address", ""))
            if mac:
                found.add(mac)
    return found


def any_device_setting(path=SETTINGS):
    """True only if the settings file says {"accept_from_any_device": true}.
    Missing, unreadable or broken file: False = the safe default."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.loads(f.read(65536))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("accept_from_any_device") is True


def sender_allowed(sender, allow, any_device, paired=paired_devices):
    """(allowed?, reason). allow: set of addresses from --allow (may be empty)."""
    if any_device:
        return True, "--any"
    if sender is None:
        return False, "sender address unknown"
    if allow:
        return (sender in allow), "--allow list"
    known = paired()
    if known is None:
        return False, "cannot ask bluetoothd for paired devices"
    return (sender in known), "paired devices"


# ---------------------------------------------------------------- main

def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Receive files over Bluetooth (OBEX Object Push via BlueZ obexd).")
    p.add_argument("--dir", default=TARGET,
                   help="folder for received files (default: %(default)s)")
    p.add_argument("--allow", action="append", default=[], metavar="MAC",
                   help="accept only from this device; may be given several times "
                        "(default: all paired devices)")
    p.add_argument("--any", action="store_true",
                   help="accept files from ANY device that can connect (not recommended)")
    p.add_argument("--settings", default=SETTINGS, metavar="FILE",
                   help='{"accept_from_any_device": true} in this file acts like --any, '
                        "checked for every push (default: %(default)s)")
    p.add_argument("--cache-dir", default=CACHE,
                   help="obexd's receive folder (default: %(default)s)")
    args = p.parse_args(argv)
    allow = set()
    for text in args.allow:
        mac = normalize_mac(text)
        if mac is None:
            p.error("not a Bluetooth address: %r" % text)
        allow.add(mac)
    args.allow = allow
    if args.any and allow:
        p.error("use either --allow or --any")
    return args


def main(argv=None):
    args = parse_args(argv)
    if Gio is None:
        sys.exit("PyGObject (python3-gi) is missing")
    target = os.path.abspath(os.path.expanduser(args.dir))
    os.makedirs(target, exist_ok=True)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    receiver = Receiver(os.path.expanduser(args.cache_dir), target, ObexDBus(bus))
    node = Gio.DBusNodeInfo.new_for_xml(XML)

    def authorize_push(params, invocation):
        """Answer FIRST, log afterwards, and refuse on every failure: obexd
        accepts a push on any other error and even when no answer comes
        within 60 s (src/manager.c agent_reply, plugins/opp.c)."""
        answered = False
        try:
            path = params.unpack()[0]
            try:
                any_now = args.any or any_device_setting(args.settings)
                sender = None if any_now else sender_of(bus, path)
                ok, why = sender_allowed(sender, args.allow, any_now)
            except Exception as err:
                sender, ok, why = None, False, "sender check failed: %r" % (err,)
            if not ok:
                invocation.return_dbus_error(REJECTED, "Not allowed")
                answered = True
                receiver.log("REJECT: %s (%s)" % (sender or "unknown device", why))
                return
            cache_name = name_for_push(receiver, path)
            invocation.return_value(GLib.Variant("(s)", (cache_name,)))
            answered = True
        except Exception as err:
            if not answered:
                invocation.return_dbus_error(REJECTED, "Internal error")
            try:
                receiver.log("ERROR in AuthorizePush: %r" % (err,))
            except Exception:
                pass

    def call(_c, _s, _o, _i, method, params, invocation):
        if method == "AuthorizePush":
            authorize_push(params, invocation)
        elif method in ("Cancel", "Release"):
            invocation.return_value(None)
        else:
            invocation.return_error_literal(Gio.DBusError.quark(),
                                            Gio.DBusError.UNKNOWN_METHOD, method)

    if hasattr(bus, "register_object_with_closures2"):  # GLib >= 2.84
        bus.register_object_with_closures2(AGENT_PATH, node.interfaces[0], call, None, None)
    else:
        bus.register_object(AGENT_PATH, node.interfaces[0], call, None, None)
    try:
        bus.call_sync(OBEXD, "/org/bluez/obex", "org.bluez.obex.AgentManager1",
                      "RegisterAgent", GLib.Variant("(o)", (AGENT_PATH,)),
                      None, Gio.DBusCallFlags.NONE, 5000, None)
    except GLib.Error as e:
        if "AlreadyExists" in str(e):
            print("Another obexd agent is already registered (another receiver running, "
                  "or the desktop's Bluetooth file sharing?). Stop it first.", file=sys.stderr)
            sys.exit(EXIT_OTHER_AGENT)  # bt-receive.service does not restart on this code
        sys.exit("Could not register the agent: %s" % e)
    who = ("ANY device" if args.any else
           ", ".join(sorted(args.allow)) if args.allow else "paired devices")
    if not args.any:
        who += " (ANY device while %s says so%s)" % (
            args.settings, ", as it does now" if any_device_setting(args.settings) else "")
    print("Ready. Files from %s go to %s" % (who, target), flush=True)
    loop = GLib.MainLoop()
    # If obexd vanishes, the registration is gone (see obexd_gone). If it is
    # already gone now, the watcher reports that right away.
    Gio.bus_watch_name_on_connection(bus, OBEXD, Gio.BusNameWatcherFlags.NONE, None,
                                     lambda _c, _n: obexd_gone(receiver, loop))
    GLib.timeout_add_seconds(1, tick, receiver)
    loop.run()
    sys.exit(1)  # only after obexd_gone; Restart=always restarts the service


if __name__ == "__main__":
    main()
