#!/bin/sh
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if ip link show eth0 >/dev/null 2>&1; then
    ip link set eth0 up 2>/dev/null || true
    if command -v udhcpc >/dev/null 2>&1; then
        udhcpc -i eth0 -n -q -t 3 2>/dev/null || true
    fi
    CUR_IP=$(ip -4 addr show dev eth0 | awk '/inet /{print $2}' | cut -d/ -f1 | head -n 1)
    if [ -z "$CUR_IP" ]; then
        ip addr add 192.168.137.2/24 dev eth0 2>/dev/null || true
        CUR_IP="192.168.137.2"
    fi
else
    CUR_IP="192.168.137.2"
fi

echo "================================================================"
echo " KV260 Real-ESRGAN x2plus INT8 + AES-256-GCM Web Dashboard"
echo " Mo trinh duyet tren laptop/PC tai: http://${CUR_IP}:8080"
echo " Nhan Ctrl+C de dung chuong trinh."
echo "================================================================"

exec python3 "$SCRIPT_DIR/kv260_demo.py" --mode web --port 8080
