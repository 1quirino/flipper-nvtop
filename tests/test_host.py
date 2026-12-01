import importlib.util
import io
import pathlib
import unittest
from unittest import mock

SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[1] / "linux" / "flipper_nvtop.py"


def load_module():
    spec = importlib.util.spec_from_file_location("flipper_nvtop", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestFlipperNvtopHost(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def test_to_int(self):
        self.assertEqual(self.mod.to_int("77"), 77)
        self.assertEqual(self.mod.to_int("147.40"), 147)
        self.assertEqual(self.mod.to_int(" 61.9 "), 61)
        self.assertEqual(self.mod.to_int(8192), 8192)
        self.assertEqual(self.mod.to_int("[N/A]"), 0)
        self.assertEqual(self.mod.to_int(""), 0)
        self.assertEqual(self.mod.to_int("1.2.3"), 0)

    def test_find_port_prefers_if02_and_skips_single_cdc(self):
        with mock.patch("glob.glob", side_effect=[["/dev/serial/by-id/usb-Flipper_if02"]]):
            self.assertEqual(self.mod.find_port(), "/dev/serial/by-id/usb-Flipper_if02")

        with mock.patch("glob.glob", side_effect=[[], ["/dev/serial/by-id/usb-Flipper_if00"]]):
            self.assertIsNone(self.mod.find_port())

        with mock.patch(
            "glob.glob",
            side_effect=[[], ["/dev/serial/by-id/usb-Flipper_a", "/dev/serial/by-id/usb-Flipper_b"]],
        ):
            self.assertEqual(self.mod.find_port(), "/dev/serial/by-id/usb-Flipper_b")

    def test_format_frame(self):
        frame = self.mod.format_frame("0", "84", "2085", "8192", "60", "180.4", "270.0", 6, 7)
        self.assertEqual(frame, "U 0 84 2085 8192 60 180 270 6 7\n")

        na_frame = self.mod.format_frame("1", "12", "512", "16376", "44", "[N/A]", "[N/A]", 15, 32)
        self.assertEqual(na_frame, "U 1 12 512 16376 44 0 0 15 32\n")

    def test_dry_run_once_prints_frames_without_serial(self):
        buf = io.StringIO()
        with mock.patch.object(self.mod, "cpu_ram", return_value=(8, 7, (10, 20))), \
             mock.patch.object(
                 self.mod,
                 "query_gpus",
                 return_value=[["0", "84", "2085", "8192", "60", "180.0", "270.0"]],
             ), \
             mock.patch("os.open", side_effect=AssertionError("must not open serial in dry-run")), \
             mock.patch("sys.stdout", buf):
            rc = self.mod.main(["--dry-run", "--once"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue(), "U 0 84 2085 8192 60 180 270 8 7\n")

    def test_disconnect_closes_fd_before_sleep(self):
        events = []

        class StopLoop(BaseException):
            pass

        def fake_close(fd):
            events.append(("close", fd))

        def fake_sleep(sec):
            events.append(("sleep", sec))
            raise StopLoop()

        with mock.patch("os.path.exists", return_value=True), \
             mock.patch("os.open", return_value=42), \
             mock.patch("subprocess.run", return_value=None), \
             mock.patch.object(self.mod, "collect_frames", side_effect=OSError("disconnect")), \
             mock.patch("os.close", side_effect=fake_close), \
             mock.patch("time.sleep", side_effect=fake_sleep):
            with self.assertRaises(StopLoop):
                self.mod.main(["--port", "/dev/fake"])

        self.assertEqual(events, [("close", 42), ("sleep", 3)])

    def test_positional_port_and_once_disconnect_exit_code(self):
        args = self.mod.parse_args(["/dev/ttyACM2", "--once", "--interval", "0.5"])
        self.assertEqual(args.serial_path, "/dev/ttyACM2")
        self.assertTrue(args.once)
        self.assertEqual(args.interval, 0.5)

        with mock.patch("os.path.exists", return_value=False):
            rc = self.mod.main(["/dev/nonexistent", "--once"])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
