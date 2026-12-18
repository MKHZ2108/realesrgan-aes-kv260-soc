# KV260 Demo Run Guide

> Language: **English** | [Tiếng Việt](HUONG_DAN_CHAY.md)

## 4-Stage Processing Pipeline on Board
Input is any standard `.png` image in `demo/images/` (16 default samples plus custom test PNGs).
1. Stage 1 (`PNG -> SW AES enc -> HW AES dec @ 0xA001_0000`): Software encrypts the image with a random nonce; the hardware AES IP decrypts and verifies the GMAC tag (a 1-bit error halts AI execution).
2. Stage 2 (`Real-ESRGAN FPGA @ 0xA000_0000 -> DDR zeroize`): Runs 352-layer x2plus INT8 inference, then zeroizes the plaintext DDR buffer.
3. Stage 3 (`HW AES enc -> output/*_sr2x.kvec`): Hardware AES IP encrypts the upscaled output with a GMAC tag (`*_sr2x.kvec`, `*_aes_encrypted.png`).
4. Stage 4 (`SW AES dec -> output/*_sr2x_decrypted.png`): Software decrypts the `.kvec` output back into a viewable PNG.

## 1. UART Boot & Menu [0-6]
Connect over PuTTY Serial (`115200` 8N1) and log in (`petalinux` then `sudo su`, or `root`):

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
sh /mnt/sd/demo/start.sh
```

- `[1]` Board Health + Bit-Exact Self-Test: Checks FPGA status, `pl0`/`pl1` clocks, `vector_01` (`102,144/102,144 B`), and AES-256-GCM TC16.
- `[2]` Run Single Image 4-Stage Pipeline: Selects one `.png`, optionally flips 1 bit (`[y/N]`), and writes output files with hardware metrics.
- `[3]` FPGA Tile Sweep Benchmark: Sweeps tile sizes (`64x64..256x256`, 5-tile quick or 11-tile full) across the `1.25 MiB` URAM threshold.
- `[4]` ARM CPU vs FPGA Speedup Benchmark: Runs INT8 inference on Cortex-A53 (`cpu_int8_bench.c` / NumPy), checks bit-exactness, and reports speedup.
- `[5]` Batch Benchmark Images: Benchmarks `N` or all images in `demo/images/` with hardware and AES-256-GCM summary metrics.
- `[6]` Decrypt & Verify .kvec on Board: Decrypts a `.kvec` file to PNG on the board (with an optional 1-bit wrong-key test).
- `[0]` Exit: Exits the interactive menu.

Outputs are saved in `demo/output/` (`bao_cao_so_lieu.txt`, `hw_tile_sweep_benchmark.{txt,csv,json}`, `hw_cpu_speedup_benchmark.{txt,csv,json}`, and output images). Unmount before powering off:

```sh
umount /mnt/sd && poweroff
```

## 2. Windows Image Preparation Helpers (`demo/images/`)
- `CHUYEN_ANH_PNG.bat`: Place `.jpg`/`.bmp`/`.webp` files into `demo/images/` and double-click to convert to lossless PNG at original resolution (originals move to `_originals/`).
- `DOWNSCALE_TILE.bat`: Double-click or drag-and-drop an image to downscale to a target tile count (`8, 6, 3, 2, 1` or custom size) before running option `[2]`.

## 3. Direct CLI Flags

```sh
python3 /mnt/sd/demo/kv260_demo.py --mode selftest
python3 /mnt/sd/demo/kv260_demo.py --mode image --source 1
python3 /mnt/sd/demo/kv260_demo.py --mode sweep --tiles 64x64,112x76,128x128,160x160,256x256
python3 /mnt/sd/demo/kv260_demo.py --mode cpu --cpu-tiles 112x76 --cpu-rrdb 23 --cpu-threads 4
python3 /mnt/sd/demo/kv260_demo.py --mode bench --limit 3
python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --source 1
python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --wrong-key --source 1
```
