#!/usr/bin/env bash
# Install flipper-nvtop systemd service on a Linux host with NVIDIA GPUs.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo: sudo $0" >&2
    exit 1
fi

for cmd in python3 systemctl; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "Missing required command: $cmd" >&2
        exit 1
    fi
done

if ! command -v nvidia-smi >/dev/null 2>&1; then
    echo "Warning: nvidia-smi not found on PATH. Install NVIDIA drivers for GPU stats." >&2
fi

d=$(dirname "$(readlink -f "$0")")
install -D -m755 "$d/flipper_nvtop.py" /opt/flipper-nvtop/flipper_nvtop.py
install -m644 "$d/flipper-nvtop.service" /etc/systemd/system/flipper-nvtop.service
systemctl daemon-reload
systemctl enable --now flipper-nvtop.service
systemctl status flipper-nvtop.service --no-pager -n 5 || true
echo "Installed flipper-nvtop.service. Tail logs with: journalctl -u flipper-nvtop -f"
