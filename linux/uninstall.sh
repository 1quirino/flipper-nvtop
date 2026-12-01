#!/usr/bin/env bash
# Remove flipper-nvtop systemd service and installed files.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo: sudo $0" >&2
    exit 1
fi

systemctl disable --now flipper-nvtop.service 2>/dev/null || true
rm -rf /opt/flipper-nvtop /etc/systemd/system/flipper-nvtop.service
systemctl daemon-reload
echo "Removed flipper-nvtop.service and /opt/flipper-nvtop."
