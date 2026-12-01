#!/usr/bin/env python3
"""Send GPU/CPU/RAM stats to a Flipper Zero (USB CDC channel 1). Stdlib only, read-only queries."""
import argparse
import glob
import os
import subprocess
import sys
import time

Q = "index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit"


def find_port():
    # Flipper in dual-CDC mode exposes two ports; channel 1 is if02 (higher-numbered ttyACM).
    p = sorted(glob.glob("/dev/serial/by-id/usb-Flipper*if02*"))
    if p:
        return p[-1]
    all_ports = sorted(glob.glob("/dev/serial/by-id/usb-Flipper*"))
    return all_ports[-1] if len(all_ports) >= 2 else None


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


def format_frame(idx, util, mem_used, mem_total, temp, power, power_lim, cpu, ram):
    return (
        f"U {to_int(idx)} {to_int(util)} {to_int(mem_used)} {to_int(mem_total)} "
        f"{to_int(temp)} {to_int(power)} {to_int(power_lim)} {to_int(cpu)} {to_int(ram)}\n"
    )


def query_gpus():
    out = subprocess.run(
        ["nvidia-smi", f"--query-gpu={Q}", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    ).stdout
    rows = []
    for ln in out.strip().splitlines():
        cols = [x.strip() for x in ln.split(",")]
        if len(cols) != 7:
            raise ValueError(f"unexpected nvidia-smi output: {ln!r}")
        rows.append(cols)
    return rows


def collect_frames(prev):
    cpu, ram, next_prev = cpu_ram(prev)
    frames = [format_frame(*row, cpu, ram) for row in query_gpus()]
    return frames, next_prev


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
    prev = None

    if args.dry_run:
        while True:
            frames, prev = collect_frames(prev)
            for frame in frames:
                sys.stdout.write(frame)
            sys.stdout.flush()
            if args.once:
                return 0
            time.sleep(args.interval)

    while True:
        port = explicit_port or find_port()
        fd = None
        done = False
        try:
            if not port or not os.path.exists(port):
                raise OSError("no flipper")
            fd = os.open(port, os.O_WRONLY | os.O_NOCTTY)
            subprocess.run(["stty", "-F", port, "raw", "-echo"], check=False)
            if args.verbose:
                print(f"connected: {port}", file=sys.stderr, flush=True)
            while True:
                frames, prev = collect_frames(prev)
                for frame in frames:
                    os.write(fd, frame.encode())
                if args.once:
                    done = True
                    break
                time.sleep(args.interval)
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
