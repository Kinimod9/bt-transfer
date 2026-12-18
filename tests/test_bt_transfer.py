"""Tests without Bluetooth and without D-Bus: python3 -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import bt_receive as rx  # noqa: E402
import bt_send as tx  # noqa: E402


class FakeObex:
    """Minimal stand-in for obexd: transfer objects with properties."""

    def __init__(self):
        self.objects = {}

    def properties(self, path):
        return dict(self.objects[path]) if path in self.objects else None

    def transfers(self):
        return {p: dict(v) for p, v in self.objects.items()}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def read(path):
    with open(path, "rb") as f:
        return f.read()


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.tmp.name, "cache")
        self.target = os.path.join(self.tmp.name, "target")
        os.makedirs(self.cache)
        self.obex = FakeObex()
        self.lines = []
        self.clock = Clock()
        self.r = rx.Receiver(self.cache, self.target, self.obex, self.lines.append, self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def push(self, path, name, data, status="complete"):
        """obexd asks, we answer, obexd writes the file and sets the status."""
        self.obex.objects[path] = {"Name": name, "Size": len(data), "Status": "queued"}
        cache_name = rx.name_for_push(self.r, path)
        write(os.path.join(self.cache, cache_name), data)
        self.obex.objects[path]["Status"] = status

    def test_batch_on_one_path_loses_nothing(self):
        # obexd reuses ONE transfer object per connection; no poll in between
        files = {"a.jpg": b"A" * 10, "b.jpg": b"B" * 20, "c.jpg": b"C" * 30}
        for name, data in files.items():
            self.push("/t/1", name, data)
        del self.obex.objects["/t/1"]  # connection closed
        self.r.poll()
        self.assertEqual({n: read(os.path.join(self.target, n)) for n in os.listdir(self.target)},
                         files)
        self.assertEqual(os.listdir(self.cache), [])

    def test_same_content_not_stored_twice_other_content_gets_suffix(self):
        self.push("/t/1", "photo.jpg", b"same")
        self.push("/t/1", "photo.jpg", b"same")
        self.push("/t/1", "photo.jpg", b"different")
        del self.obex.objects["/t/1"]
        self.r.poll()
        self.assertEqual(sorted(os.listdir(self.target)), ["photo.jpg", "photo_2.jpg"])
        self.assertEqual(read(os.path.join(self.target, "photo_2.jpg")), b"different")
        self.assertTrue(any("not stored twice" in line for line in self.lines))

    def test_unsafe_name_stays_in_folder(self):
        self.push("/t/1", "../../evil.sh", b"x")
        del self.obex.objects["/t/1"]
        self.r.poll()
        self.assertEqual(os.listdir(self.target), ["evil.sh"])

    def test_left_over_file_recovered_after_settle_time(self):
        write(os.path.join(self.cache, "old.jpg"), b"old")
        self.r.poll()
        self.clock.t += rx.SETTLE_TIME - 1
        self.r.poll()
        self.assertFalse(os.path.exists(self.target) and os.listdir(self.target))
        self.clock.t += 2
        self.r.poll()
        self.assertEqual(os.listdir(self.target), ["old.jpg"])
        self.assertTrue(any(line.startswith("RECOVERED: old.jpg") for line in self.lines))

    def test_file_of_running_transfer_not_recovered(self):
        self.obex.objects["/t/9"] = {"Name": "busy.jpg", "Status": "active"}
        write(os.path.join(self.cache, "busy.jpg"), b"half")
        for _ in range(3):
            self.r.poll()
            self.clock.t += rx.SETTLE_TIME
        self.assertFalse(os.path.exists(os.path.join(self.target, "busy.jpg")))


class HelperTest(unittest.TestCase):
    def test_move_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "s"), os.path.join(d, "d")
            write(src, b"new")
            write(dst, b"old")
            self.assertFalse(rx.move_no_clobber(src, dst))
            self.assertEqual(read(dst), b"old")
            self.assertTrue(os.path.exists(src))

    def test_normalize_mac(self):
        for mod in (rx, tx):
            self.assertEqual(mod.normalize_mac("12-34-56-ab-cd-ef"), "12:34:56:AB:CD:EF")
            self.assertIsNone(mod.normalize_mac("12:34:56:AB:CD"))
            self.assertIsNone(mod.normalize_mac("phone"))
            self.assertIsNone(mod.normalize_mac("12:34:56:AB:CD:ZZ"))

    def test_sender_allowed(self):
        mac, other = "AA:BB:CC:DD:EE:FF", "11:22:33:44:55:66"
        paired = lambda: {mac}  # noqa: E731
        self.assertEqual(rx.sender_allowed(mac, set(), False, paired)[0], True)
        self.assertEqual(rx.sender_allowed(other, set(), False, paired)[0], False)
        self.assertEqual(rx.sender_allowed(None, set(), False, paired)[0], False)
        self.assertEqual(rx.sender_allowed(other, {other}, False, paired)[0], True)
        self.assertEqual(rx.sender_allowed(mac, {other}, False, paired)[0], False)
        self.assertEqual(rx.sender_allowed(None, set(), True, paired)[0], True)
        self.assertEqual(rx.sender_allowed(mac, set(), False, lambda: None)[0], False)

    def test_any_device_setting(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "receive.json")
            self.assertFalse(rx.any_device_setting(path))  # missing -> safe default
            for text, expected in (('{"accept_from_any_device": true}', True),
                                   ('{"accept_from_any_device": false}', False),
                                   ('{"accept_from_any_device": "yes"}', False),
                                   ('[true]', False), ('{broken', False), ('', False)):
                write(path, text.encode())
                self.assertEqual(rx.any_device_setting(path), expected, text)

    def test_find_device(self):
        devices = [("12:34:56:AB:CD:EF", "Kim's Phone", True), ("66:77:88:99:AA:BB", "Gamepad", False)]
        self.assertEqual(tx.find_device("phone", devices), "12:34:56:AB:CD:EF")
        self.assertEqual(tx.find_device("66:77:88:99:aa:bb", devices), "66:77:88:99:AA:BB")
        with self.assertRaises(ValueError):
            tx.find_device("tablet", devices)
        with self.assertRaises(ValueError):
            tx.find_device("e", devices)  # matches both names
        two = [("12:34:56:AB:CD:EF", "Phone", True), ("12:34:56:AB:CD:01", "Phone 2", False)]
        self.assertEqual(tx.find_device("phone", two), "12:34:56:AB:CD:EF")  # exact name wins

    def test_send_arguments(self):
        with self.assertRaises(SystemExit):
            tx.parse_args(["phone"])  # no file
        self.assertTrue(tx.parse_args(["--list"]).list)

    def test_receive_arguments(self):
        a = rx.parse_args(["--allow", "aa:bb:cc:dd:ee:ff", "--dir", "/x"])
        self.assertEqual(a.allow, {"AA:BB:CC:DD:EE:FF"})
        with self.assertRaises(SystemExit):
            rx.parse_args(["--allow", "nonsense"])
        with self.assertRaises(SystemExit):
            rx.parse_args(["--any", "--allow", "aa:bb:cc:dd:ee:ff"])


if __name__ == "__main__":
    unittest.main()
