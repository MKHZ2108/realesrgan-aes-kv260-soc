#!/bin/sh
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "================================================================"
echo " KV260 Real-ESRGAN x2plus INT8 + AES-256-GCM Interactive CLI"
echo " Nhan Ctrl+C hoac chon [0] de thoat."
echo "================================================================"

exec python3 "$SCRIPT_DIR/kv260_demo.py" "$@"
