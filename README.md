# flipper-nvtop

Live `nvtop`-style GPU monitor on a Flipper Zero plugged into a Linux machine over USB.

![Flipper Zero running GPU nvtop](assets/demo.gif)

```text
Linux host (nvidia-smi + /proc) -> flipper_nvtop.py -> USB CDC ch.1 -> Flipper app "GPU nvtop"
```

## Quick start

### 1. Install the Flipper app

**Option A: Prebuilt `.fap` (fastest)**

Download `nvtop_view-official.fap` from [Releases](https://github.com/1quirino/flipper-nvtop/releases) and copy it to `/ext/apps/Tools/` on the Flipper SD card (via qFlipper or microSD), then open **Apps -> Tools -> GPU nvtop**.

**Option B: Build from source with `ufbt`**

Requires Python 3 and [`ufbt`](https://pypi.org/project/ufbt/).

```bash
pip install ufbt
git clone https://github.com/1quirino/flipper-nvtop.git
cd flipper-nvtop/app

ufbt update -c release
ufbt
```

This writes `app/dist/nvtop_view.fap`. Copy it to `/ext/apps/Tools/`, or install and start it over USB (close qFlipper first):

```bash
# macOS
ufbt launch FLIP_PORT=/dev/cu.usbmodemflip_<name>1

# Linux
ufbt launch FLIP_PORT=/dev/ttyACM0
```

### 2. Install the Linux daemon

Requires Linux with NVIDIA drivers (`nvidia-smi`) and Python 3. No third-party Python packages needed.

```bash
git clone https://github.com/1quirino/flipper-nvtop.git
sudo ./flipper-nvtop/linux/install.sh
```

This installs `/opt/flipper-nvtop/flipper_nvtop.py` and enables `flipper-nvtop.service` as a hardened non-root service (`DynamicUser=yes`, `SupplementaryGroups=dialout video`, `ProtectSystem=strict`, `NoNewPrivileges=yes`).

The daemon streams `nvidia-smi --loop-ms`, reads `/proc/stat` and `/proc/meminfo`, configures the serial port with Python's built-in `termios`, and writes non-blocking frames to Flipper USB CDC channel 1. If the Flipper is unplugged or the app is closed, it closes the handle immediately and retries every 3 seconds.

Check service logs:

```bash
journalctl -u flipper-nvtop -f
```

Uninstall cleanly:

```bash
sudo ./flipper-nvtop/linux/uninstall.sh
```

## What's on screen

```text
GPU0 84%  60C 180W
UTL [================  ]
MEM [=====             ]
PWR [============      ]
2.0/8G       CPU6 RAM7
▂▃▅▆▇▇▆▆▇▇▇▆▅▆▇▇▇▆▇▇▇▇▆▇
```

- Top line: GPU index, utilization %, temperature (C), power draw (W)
- Bars: `UTL` (GPU utilization), `MEM` (VRAM used / total), `PWR` (power draw / power limit)
- Footer: VRAM in GiB (`used/total`), host `CPU%` and `RAM%`
- Bottom: 64-sample rolling GPU utilization sparkline (1 sample/sec)
- Controls:
  - `Left` / `Right`: cycles detected GPUs (up to 4; no-op on single-GPU rigs)
  - `OK`: toggles backlight keep-on (enabled by default; automatically restored on exit)
  - `Back`: exits and restores normal USB mode and backlight settings
- Idle state: shows `Waiting for host...` / `plug into USB host` after 5 seconds without a frame

The Flipper app switches USB to `usb_cdc_dual` and listens on channel 1 (`if02`), leaving the default CLI serial port (channel 0 / `if00`) untouched. Redraws only happen when new telemetry arrives, a button is pressed, or the 5-second timeout flips.

## CLI options and testing

Test `nvidia-smi` and `/proc` parsing without a Flipper plugged in:

```bash
python3 linux/flipper_nvtop.py --dry-run --once
```

Available flags:

- `--port PATH` (or positional `serial_path`): explicit serial device path (default: auto-detect Flipper `if02`)
- `--interval SEC`: polling interval in seconds (default: `1.0`)
- `--dry-run`: print formatted frames to stdout instead of opening serial
- `--once`: emit one sample batch and exit
- `--verbose`: log connect and disconnect events to stderr

Run the host unit tests:

```bash
python3 -m unittest discover -s tests -v
```

## Repo layout

- `app/` (`nvtop.c`, `application.fam`, `icon.png`): 229-line Flipper Zero C app, 5.5 KiB compiled `.fap`
- `linux/` (`flipper_nvtop.py`, `flipper-nvtop.service`, `install.sh`, `uninstall.sh`): 226-line stdlib-only Python daemon and hardened `systemd` unit
- `tests/` (`test_host.py`): stdlib `unittest` suite covering port discovery, `termios` setup, streaming `nvidia-smi`, dry-run sampling, non-blocking writes, and disconnect cleanup

## Serial wire protocol

ASCII lines terminated by `\n`, sent over USB CDC channel 1 (`if02`) once per second per GPU:

```text
U <idx> <util%> <memUsedMiB> <memTotMiB> <tempC> <powerW> <powerLimW> <cpu%> <ram%>
```

Example:

```text
U 0 84 2085 8192 60 180 270 6 7
```

| Field | Type | Description |
| --- | --- | --- |
| `U` | literal | Frame prefix |
| `idx` | int `0..3` | GPU index (`MAX_GPU = 4`) |
| `util%` | int `0..100` | GPU utilization percent |
| `memUsedMiB` | int | Used VRAM in MiB |
| `memTotMiB` | int | Total VRAM in MiB |
| `tempC` | int | GPU temperature in Celsius |
| `powerW` | int | Current power draw in Watts |
| `powerLimW` | int | Power limit in Watts |
| `cpu%` | int `0..100` | Host CPU utilization percent |
| `ram%` | int `0..100` | Host RAM utilization percent |

Because the protocol is plain newline-delimited integers, you can swap the Python script for any sender (AMD `rocm-smi`, Apple Silicon `powermetrics`, remote SSH forwarder, etc.) without touching the Flipper app.

## Notes

- `ufbt launch` prints `Device not configured` right after starting the app. That is expected because switching to dual-CDC re-enumerates USB.
- Exit the app (`Back` on the Flipper) before running `ufbt launch` again. While the app is running two serial ports exist, so pin the CLI port with `FLIP_PORT` if needed.
- Quit qFlipper before using `ufbt launch`; qFlipper holds the CLI serial port open.
- Firmware API version must match the SDK that built the `.fap` (for example, Official 1.4.3 uses API 87.1).
- On distros where serial devices belong to `uucp` instead of `dialout` (such as Arch Linux), change `SupplementaryGroups=dialout video` to `uucp video` in `/etc/systemd/system/flipper-nvtop.service`.
- Autostart: `flipper-nvtop.service` starts on boot and reconnects on its own. On the Flipper, pin `GPU nvtop` as a Desktop favorite (Settings -> Desktop -> Favorite Apps) for quick launch.

## License

[MIT](LICENSE)

Built by Juan Quirino ([@1swe_](https://x.com/1swe_) on X).
