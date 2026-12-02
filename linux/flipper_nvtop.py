#!/usr/bin/env python3
"""Send GPU/CPU/RAM stats to a Flipper Zero (USB CDC channel 1). Stdlib only, read-only queries."""
import argparse
import glob
import os
import subprocess
import sys
import termios
import time
import tty

Q = "index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit"


def find_port():
    # Flipper in dual-CDC mode exposes two ports; channel 1 is if02.
    p = sorted(glob.glob("/dev/serial/by-id/usb-Flipper*if02*"))
    if p:
        return p[-1]
    groups = {}
    for path in sorted(glob.glob("/dev/serial/by-id/usb-Flipper*")):
        if "-if" in path:
            prefix = path.rsplit("-if", 1)[0]
            groups.setdefault(prefix, []).append(path)
    for ports in groups.values():
        if len(ports) >= 2:
            return ports[-1]
    return None


def to_int(val):
    s = str(val).strip()
    return int(float(s)) if s.replace(".", "", 1).isdigit() else 0


def cpu_ram(prev):
    with open("/proc/stat") as f:
        v = list(map(int, f.readline().split()[1:]))
    idle, tot = v[3] + v[4], sum(v)
    cpu = 0 if not prev else int(100 * (1 - (idle - prev[0]) / max(1, tot - prev[1])))
    with open("/proc/meminfo") as f:
        m = {line.split(":")[0]: int(line.split()[1]) for line in f}
    ram = int(100 * (1 - m["MemAvailable"] / m["MemTotal"]))
    return cpu, ram, (idle, tot)


def sample_once_cpu_ram():
    _, _, prev = cpu_ram(None)
    time.sleep(0.1)
    cpu, ram, _ = cpu_ram(prev)
    return cpu, ram


def format_frame(idx, util, mem_used, mem_total, temp, power, power_lim, cpu, ram):
    return (
        f"U {to_int(idx)} {to_int(util)} {to_int(mem_used)} {to_int(mem_total)} "
        f"{to_int(temp)} {to_int(power)} {to_int(power_lim)} {to_int(cpu)} {to_int(ram)}\n"
    )


def parse_gpu_line(line):
    cols = [x.strip() for x in line.split(",")]
    if len(cols) != 7:
        raise ValueError(f"unexpected nvidia-smi output: {line!r}")
    return cols


def query_gpus_once():
    out = subprocess.run(
        ["nvidia-smi", f"--query-gpu={Q}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    ).stdout
    return [parse_gpu_line(ln) for ln in out.strip().splitlines() if ln.strip()]


def collect_frames_once():
    cpu, ram = sample_once_cpu_ram()
    return [format_frame(*row, cpu, ram) for row in query_gpus_once()]


def configure_serial(fd):
    try:
        tty.setraw(fd)
    except termios.error:
        pass


def write_frame(fd, data):
    try:
        os.write(fd, data)
        return True
    except BlockingIOError:
        return False


def stop_proc(proc):
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
    except OSError:
        pass
    if proc.stdout is not None:
        try:
            proc.stdout.close()
        except OSError:
            pass


def stream_frames(interval):
    loop_ms = max(100, int(round(interval * 1000)))
    cmd = [
        "nvidia-smi",
        f"--query-gpu={Q}",
        "--format=csv,noheader,nounits",
        f"--loop-ms={loop_ms}",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    prev = None
    cpu = ram = 0
    last_cpu_ts = None
    refresh_gap = min(0.5, interval * 0.5)
    try:
        assert proc.stdout is not None
        for ln in proc.stdout:
            ln = ln.strip()
            if not ln:
                continue
            row = parse_gpu_line(ln)
            now = time.monotonic()
            if last_cpu_ts is None or (now - last_cpu_ts) >= refresh_gap:
                cpu, ram, prev = cpu_ram(prev)
                last_cpu_ts = now
            yield format_frame(*row, cpu, ram)
        rc = proc.wait()
        if rc != 0:
            raise subprocess.CalledProcessError(rc, cmd)
    finally:
        stop_proc(proc)


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Send live NVIDIA GPU, CPU, and RAM stats to a Flipper Zero over USB CDC ch.1."
    )
    p.add_argument("serial_path", nargs="?", help="Optional explicit serial path (backwards-compatible)")
    p.add_argument("--port", help="Explicit serial device path (default: auto-detect Flipper if02)")
    p.add_argument("--interval", type=float, default=1.0, help="Polling interval in seconds (default: 1.0)")
    p.add_argument("--dry-run", action="store_true", help="Print frames to stdout instead of writing to serial")
    p.add_argument("--once", action="store_true", help="Emit one sample batch and exit")
    p.add_argument("--verbose", action="store_true", help="Log connect and disconnect events to stderr")
    args = p.parse_args(argv)
    if args.interval <= 0:
        p.error("--interval must be > 0")
    return args


def main(argv=None):
    args = parse_args(argv)
    explicit_port = args.port or args.serial_path

    if args.dry_run:
        if args.once:
            for frame in collect_frames_once():
                sys.stdout.write(frame)
            sys.stdout.flush()
            return 0
        for frame in stream_frames(args.interval):
            sys.stdout.write(frame)
            sys.stdout.flush()
        return 0

    while True:
        port = explicit_port or find_port()
        fd = None
        done = False
        try:
            if not port or not os.path.exists(port):
                raise OSError("no flipper")
            fd = os.open(port, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
            configure_serial(fd)
            if args.verbose:
                print(f"connected: {port}", file=sys.stderr, flush=True)
            if args.once:
                for frame in collect_frames_once():
                    write_frame(fd, frame.encode())
                done = True
            else:
                for frame in stream_frames(args.interval):
                    write_frame(fd, frame.encode())
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            if args.verbose:
                print(f"disconnected ({exc}); retrying in 3s", file=sys.stderr, flush=True)
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        if done:
            return 0
        if args.once:
            return 1
        time.sleep(3)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
