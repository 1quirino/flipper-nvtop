import importlib.util
import io
import os
import pathlib
import unittest
from unittest import mock

SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[1] / "linux" / "flipper_nvtop.py"


def load_module():
    spec = importlib.util.spec_from_file_location("flipper_nvtop", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakePopen:
    def __init__(self, lines, returncode=0):
        self.stdout = io.StringIO("".join(lines))
        self.returncode = returncode
        self.terminated = False
        self.killed = False
        self._running = True

    def poll(self):
        return None if self._running else self.returncode

    def terminate(self):
        self.terminated = True
        self._running = False

    def kill(self):
        self.killed = True
        self._running = False

    def wait(self, timeout=None):
        self._running = False
        return self.returncode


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

    def test_find_port_dual_cdc_and_multi_flipper_guard(self):
        # Direct if02 match
        with mock.patch("glob.glob", side_effect=[["/dev/serial/by-id/usb-Flipper_A-if02"]]):
            self.assertEqual(self.mod.find_port(), "/dev/serial/by-id/usb-Flipper_A-if02")

        # Single Flipper in single-CDC mode -> None
        with mock.patch("glob.glob", side_effect=[[], ["/dev/serial/by-id/usb-Flipper_A-if00"]]):
            self.assertIsNone(self.mod.find_port())

        # Two different Flippers both in single-CDC mode -> must NOT hijack second Flipper's CLI!
        with mock.patch(
            "glob.glob",
            side_effect=[
                [],
                [
                    "/dev/serial/by-id/usb-Flipper_Alpha-if00",
                    "/dev/serial/by-id/usb-Flipper_Beta-if00",
                ],
            ],
        ):
            self.assertIsNone(self.mod.find_port())

        # Same Flipper exposing two interfaces without if02 -> picks higher interface
        with mock.patch(
            "glob.glob",
            side_effect=[
                [],
                [
                    "/dev/serial/by-id/usb-Flipper_Alpha-if00",
                    "/dev/serial/by-id/usb-Flipper_Alpha-if01",
                ],
            ],
        ):
            self.assertEqual(self.mod.find_port(), "/dev/serial/by-id/usb-Flipper_Alpha-if01")

    def test_format_frame(self):
        frame = self.mod.format_frame("0", "84", "2085", "8192", "60", "180.4", "270.0", 6, 7)
        self.assertEqual(frame, "U 0 84 2085 8192 60 180 270 6 7\n")

        na_frame = self.mod.format_frame("1", "12", "512", "16376", "44", "[N/A]", "[N/A]", 15, 32)
        self.assertEqual(na_frame, "U 1 12 512 16376 44 0 0 15 32\n")

    def test_dry_run_once_samples_real_cpu_without_serial(self):
        buf = io.StringIO()
        # Simulate two /proc/stat snapshots 0.1s apart (50% CPU load) + /proc/meminfo (25% RAM)
        stat_1 = "cpu  100 0 0 100 0 0 0 0 0 0\n"
        stat_2 = "cpu  150 0 0 150 0 0 0 0 0 0\n"
        meminfo = "MemTotal:       1000 kB\nMemAvailable:    750 kB\n"
        stat_iter = iter([stat_1, stat_2])

        def fake_open(path, *args, **kwargs):
            if path == "/proc/stat":
                return io.StringIO(next(stat_iter))
            if path == "/proc/meminfo":
                return io.StringIO(meminfo)
            raise AssertionError(f"unexpected open({path!r})")

        with mock.patch("builtins.open", side_effect=fake_open), \
             mock.patch("time.sleep") as mock_sleep, \
             mock.patch.object(
                 self.mod,
                 "query_gpus_once",
                 return_value=[["0", "84", "2085", "8192", "60", "180.0", "270.0"]],
             ), \
             mock.patch("os.open", side_effect=AssertionError("must not open serial in dry-run")), \
             mock.patch("sys.stdout", buf):
            rc = self.mod.main(["--dry-run", "--once"])

        self.assertEqual(rc, 0)
        mock_sleep.assert_called_once_with(0.1)
        self.assertEqual(buf.getvalue(), "U 0 84 2085 8192 60 180 270 50 25\n")

    def test_configure_serial_uses_termios_tty_setraw(self):
        with mock.patch("tty.setraw") as mock_setraw:
            self.mod.configure_serial(99)
        mock_setraw.assert_called_once_with(99)

    def test_write_frame_handles_nonblocking_eagain(self):
        with mock.patch("os.write", side_effect=BlockingIOError("would block")):
            self.assertFalse(self.mod.write_frame(42, b"U 0 50 1000 8192 55 120 270 10 20\n"))

    def test_streaming_popen_terminates_and_closes_fd_before_sleep_on_disconnect(self):
        events = []
        fake_proc = FakePopen(
            [
                "0, 84, 2085, 8192, 60, 180.0, 270.0\n",
                "0, 80, 2085, 8192, 61, 170.0, 270.0\n",
            ]
        )

        class StopLoop(BaseException):
            pass

        orig_terminate = fake_proc.terminate

        def tracked_terminate():
            events.append(("terminate",))
            orig_terminate()

        fake_proc.terminate = tracked_terminate

        def fake_open(path, flags):
            self.assertEqual(flags, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
            return 42

        def fake_write(fd, data):
            events.append(("write", fd, data.decode()))
            raise OSError("disconnect")

        def fake_close(fd):
            events.append(("close", fd))

        def fake_sleep(sec):
            events.append(("sleep", sec))
            raise StopLoop()

        with mock.patch("os.path.exists", return_value=True), \
             mock.patch("os.open", side_effect=fake_open), \
             mock.patch("tty.setraw") as mock_setraw, \
             mock.patch("subprocess.Popen", return_value=fake_proc) as mock_popen, \
             mock.patch.object(self.mod, "cpu_ram", return_value=(8, 7, (10, 20))), \
             mock.patch("os.write", side_effect=fake_write), \
             mock.patch("os.close", side_effect=fake_close), \
             mock.patch("time.sleep", side_effect=fake_sleep):
            with self.assertRaises(StopLoop):
                self.mod.main(["--port", "/dev/fake", "--interval", "1.5"])

        mock_setraw.assert_called_once_with(42)
        cmd = mock_popen.call_args[0][0]
        self.assertIn("--loop-ms=1500", cmd)
        self.assertTrue(fake_proc.terminated)
        self.assertEqual(
            events,
            [
                ("write", 42, "U 0 84 2085 8192 60 180 270 8 7\n"),
                ("terminate",),
                ("close", 42),
                ("sleep", 3),
            ],
        )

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
