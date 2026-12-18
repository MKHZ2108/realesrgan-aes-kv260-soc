# Kria KV260 Quick Start (Type-1 microSD Card)

> Language: **English** | [Tiếng Việt](README_COPY_SD.md)

## 1. Quick Boot via PuTTY (Serial `115200` 8N1)
Power on the KV260 (12V), log in (`root` / `root` or `petalinux` then `sudo su`), and run:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd   # use mmcblk1p1 if lsblk reports it
sh /mnt/sd/demo/start.sh
```

Interactive menu `[1-6]` (`0` to exit):
- `[1]` Board Health + Bit-Exact Self-Test: Verifies FPGA status, `pl0`/`pl1` clocks, `vector_01` (`102,144/102,144 B`), and AES-256-GCM TC16.
- `[2]` Run Single Image 4-Stage Pipeline: Runs the 4-stage flow on a `.png` image (optional 1-bit tamper test) and saves outputs + `.kvec`.
- `[3]` FPGA Tile Sweep Benchmark: Sweeps tile sizes across the `1.25 MiB` (40 x URAM288) boundary.
- `[4]` ARM CPU vs FPGA Speedup Benchmark: Runs bit-exact INT8 reference inference on ARM CPU and measures FPGA speedup.
- `[5]` Batch Benchmark Images: Benchmarks `N` or all sample images in `demo/images/`.
- `[6]` Decrypt & Verify .kvec on Board: Decrypts a `.kvec` file to `.png` directly on the KV260.

## 2. FAT32 microSD Root Layout
Copy these 5 entries to the FAT32 microSD root (download `image.ub` from `kv260_sd_boot_v1.0.0.zip` in GitHub Release `v1.0.0` if missing):

```text
<SD_ROOT>/
├── BOOT.BIN     (FSBL + PMUFW + PL Bitstream + U-Boot)
├── image.ub     (Linux Kernel 6.12 + Device Tree + Initramfs Python 3 + devmem2)
├── boot.scr     (Loads system.bit onto FPGA and boots image.ub)
├── system.bit   (Real-ESRGAN x2plus 200 MHz + AES-256-GCM 100 MHz bitstream)
└── demo/        (start.sh, kv260_demo.py, drivers/benchmarks, x2plus_v4.bin, images/, output/)
```

See [RUN_GUIDE.en.md](../sd_card_root/demo/RUN_GUIDE.en.md) for CLI flags and Windows image preparation helpers.
