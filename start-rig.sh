#!/usr/bin/env sh
# Bit2gether (Linux / macOS) - runs in the background; quit from the dashboard's power button
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi
mkdir -p rig_data
nohup "$PY" -m rig "$@" >> rig_data/rig.log 2>&1 &
echo "Bit2gether กำลังเปิด… (ปิดโปรแกรมได้จากปุ่มปิดในแดชบอร์ด)"
