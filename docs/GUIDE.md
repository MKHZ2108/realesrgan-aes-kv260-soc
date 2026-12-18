# Operation & Development Guide

> Language: **English** | [Tiếng Việt](HUONG_DAN_VAN_HANH_VA_PHAT_TRIEN.md)

This guide covers running the PC simulator, booting on the KV260 board, editing RTL in Vivado 2025.2, running XSim, and rebuilding PetaLinux.

## 1. PC Demo & Simulation (Standard Python 3)

The scripts in [`kv260_sd_deploy/sd_card_root/demo/`](../kv260_sd_deploy/sd_card_root/demo/) rely only on Python's standard library.

```powershell
# Interactive menu [0-6]
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim

# Direct CLI modes
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode image --source 1
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode sweep --tiles 64x64,112x76,128x128,160x160,256x256
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode cpu --cpu-tiles 112x76 --cpu-rrdb 1 --cpu-threads 4
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode bench --limit 3
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode decrypt --source 1
```

Standalone `.kvec` tool (`pc_aes_tool.py`):

```powershell
cd kv260_sd_deploy/sd_card_root/demo
python pc_aes_tool.py encrypt images/01_plate.png output/01_plate_in.kvec
python pc_aes_tool.py decrypt output/01_plate_sr2x.kvec
python pc_aes_tool.py decrypt --wrong-key output/01_plate_sr2x.kvec
```

Additional helpers:
- Windows batch helpers in [`demo/images/`](../kv260_sd_deploy/sd_card_root/demo/images/): `CHUYEN_ANH_PNG.bat` converts `.jpg`/`.bmp`/`.webp` to lossless PNG; `DOWNSCALE_TILE.bat` resizes large images to KV260 tile counts (`8, 6, 3, 2, 1`).
- Browser dataflow visualizer: open [`docs/mo-phong-luong-du-lieu/index.html`](mo-phong-luong-du-lieu/index.html) or view the diagrams in [`docs/so-do-luong-du-lieu/`](so-do-luong-du-lieu/).

## 2. Running on AMD Kria KV260

1. Copy [`kv260_sd_deploy/sd_card_root/`](../kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, `demo/`) and download `image.ub` (~58 MB) from [Release `v1.0.0`](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) onto the root of a FAT32 microSD card.
2. Set the KV260 boot mode switches to SD boot and open UART at `115200 8N1`.
3. Log in (`root` / `root`, or `petalinux` then `sudo su`) and start the menu:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
sh /mnt/sd/demo/start.sh
```

Before pulling the SD card, run `umount /mnt/sd && poweroff`. See [`RUN_GUIDE.en.md`](../kv260_sd_deploy/sd_card_root/demo/RUN_GUIDE.en.md) for details, or inspect saved hardware outputs in [`benchmarks/kv260_sd_card_results/`](../benchmarks/kv260_sd_card_results/README.md).

## 3. Opening & Building in Vivado 2025.2

On Windows, keep the clone path short (`< 70` chars, e.g. `D:\kv260_soc`) due to Vivado's 260-character path limit. If Vivado flags missing board parts, install `xilinx.com:kv260_som:part0:1.4` via **Tools -> Vivado Store -> Boards**.

- Open the routed project directly: `vivado Vivado/project/project.xpr`
- Or regenerate it from Tcl: `vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl`

When modifying the Real-ESRGAN IP RTL:
1. Edit files under [`ip/realesrgan_x2plus/rtl/`](../ip/realesrgan_x2plus/rtl/) and verify with XSim first.
2. Copy the updated `.v`/`.sv` files to [`Vivado/ip_repo_realesrgan_aes/realesrgan/src/`](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/). Leave `Vivado/ip_repo_realesrgan_aes/aes/` untouched unless intentionally changing the AES IP.
3. Run the automated IP upgrade + synth + route build (refreshes `Vivado/reports/`, `Vivado/hw_export/`, and `kv260_sd_deploy/sd_card_root/system.bit`):

```powershell
$env:VIVADO_JOBS = "16"
vivado -mode batch -nojournal -nolog -source Vivado/upgrade_and_build.tcl
```

For C/C++ or PYNQ integration, see [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h), [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h), and [`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py).

## 4. XSim, INT8 Packing & PetaLinux

### RTL Simulation (Vivado XSim)

```powershell
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --local-bytes 4096 --burst-beats 16
# Optional custom install path:
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --vivado-bin "C:\Xilinx\Vivado\2025.2\bin" --local-bytes 4096
```

### INT8 Weights & Fixtures (`torch`, `numpy`, `pillow`)

FP32 model source is in [`models/fp32/`](../models/fp32/), calibration script in [`simulation/int8-reference/run.py`](../simulation/int8-reference/run.py), and calibrated reference files in [`ip/realesrgan_x2plus/reference/`](../ip/realesrgan_x2plus/reference/):

```powershell
python ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
python ip/realesrgan_x2plus/pack_x2plus_hw.py fixture --output ip/realesrgan_x2plus/out/fix_custom --width 8 --height 8 --num-rrdb 2
```

### Rebuild PetaLinux 2025.2 (Only If XSA Address Map or DTSI Changes)

On a Linux host with PetaLinux 2025.2 sourced, using [`system-user.dtsi`](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi) and [`build_petalinux_kieu1.sh`](../kv260_sd_deploy/petalinux_kieu1/build_petalinux_kieu1.sh):

```bash
XSA_PATH=/path/to/realesrgan_aes_soc_wrapper.xsa \
DTSI_SRC=/path/to/kv260_sd_deploy/petalinux_kieu1/system-user.dtsi \
OUT_DIR=/path/to/out_sd_boot \
bash kv260_sd_deploy/petalinux_kieu1/build_petalinux_kieu1.sh
```
