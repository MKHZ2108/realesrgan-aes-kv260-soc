#!/bin/sh
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

NET_IF=""
for cand in end0 eth0; do
    if ip link show "$cand" >/dev/null 2>&1; then
        NET_IF="$cand"
        break
    fi
done

if [ -n "$NET_IF" ]; then
    ip link set "$NET_IF" up 2>/dev/null || true
    if command -v udhcpc >/dev/null 2>&1; then
        udhcpc -i "$NET_IF" -n -q -t 3 2>/dev/null || true
    fi
    CUR_IP=$(ip -4 addr show dev "$NET_IF" | awk '/inet /{print $2}' | cut -d/ -f1 | head -n 1)
    if [ -z "$CUR_IP" ]; then
        ip addr add 192.168.137.2/24 dev "$NET_IF" 2>/dev/null || true
        CUR_IP="192.168.137.2"
    fi
else
    CUR_IP="192.168.137.2"
fi

echo "================================================================"
echo " KV260 Real-ESRGAN x2plus INT8 + AES-256-GCM Web Dashboard"
echo " Giao dien mang: ${NET_IF:-none} -> http://${CUR_IP}:8080"
echo " Nhan Ctrl+C de dung chuong trinh."
echo "================================================================"

exec python3 "$SCRIPT_DIR/kv260_demo.py" --mode web --port 8080
