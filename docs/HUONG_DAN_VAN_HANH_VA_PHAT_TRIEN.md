# Hướng dẫn Vận hành & Phát triển Thêm

> Ngôn ngữ: [English](GUIDE.md) | **Tiếng Việt**

Hướng dẫn nhanh các bước chạy thử trên PC, chạy trên board KV260, mở/sửa project Vivado 2025.2, mô phỏng XSim và build lại PetaLinux.

## 1. Chạy thử Demo & Benchmark trên PC (Python 3 chuẩn)

Bộ script trong [`kv260_sd_deploy/sd_card_root/demo/`](../kv260_sd_deploy/sd_card_root/demo/) chỉ dùng thư viện chuẩn Python 3, không cần cài thêm package.

```powershell
# Mở menu tương tác [0-6]
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim

# Hoặc chạy thẳng từng chế độ:
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode image --source 1
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode sweep --tiles 64x64,112x76,128x128,160x160,256x256
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode cpu --cpu-tiles 112x76 --cpu-rrdb 1 --cpu-threads 4
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode bench --limit 3
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode decrypt --source 1
```

Công cụ mã hóa/giải mã `.kvec` độc lập (`pc_aes_tool.py`):

```powershell
cd kv260_sd_deploy/sd_card_root/demo
python pc_aes_tool.py encrypt images/01_plate.png output/01_plate_in.kvec
python pc_aes_tool.py decrypt output/01_plate_sr2x.kvec
python pc_aes_tool.py decrypt --wrong-key output/01_plate_sr2x.kvec
```

Tiện ích kèm theo:
- Trong [`demo/images/`](../kv260_sd_deploy/sd_card_root/demo/images/) có `CHUYEN_ANH_PNG.bat` (chuyển ảnh `.jpg`/`.bmp`/`.webp` sang PNG không mất dữ liệu) và `DOWNSCALE_TILE.bat` (thu nhỏ ảnh theo đúng số tile `8, 6, 3, 2, 1`).
- Mở [`docs/mo-phong-luong-du-lieu/index.html`](mo-phong-luong-du-lieu/index.html) bằng trình duyệt để xem mô phỏng luồng dữ liệu, hoặc xem ảnh sơ đồ tại [`docs/so-do-luong-du-lieu/`](so-do-luong-du-lieu/).

## 2. Chạy thực tế trên AMD Kria KV260

1. Chép các file trong [`kv260_sd_deploy/sd_card_root/`](../kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, `demo/`) cùng file `image.ub` (~58 MB) tải từ [Release `v1.0.0`](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) vào thư mục gốc thẻ microSD FAT32.
2. Gạt switch sang chế độ SD Boot, cắm USB UART mở PuTTY (`115200 8N1`).
3. Đăng nhập (`root` / `root`, hoặc `petalinux` rồi `sudo su`) và chạy:

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
sh /mnt/sd/demo/start.sh
```

Trước khi rút thẻ nhớ hãy chạy `umount /mnt/sd && poweroff`. Chi tiết lệnh nằm trong [`HUONG_DAN_CHAY.md`](../kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md); bộ số liệu chạy thật đã lưu ở [`benchmarks/kv260_sd_card_results/`](../benchmarks/kv260_sd_card_results/README.vi.md).

## 3. Mở Project & Build lại bằng Vivado 2025.2

Trên Windows, hãy clone repo vào đường dẫn ngắn (`< 70` ký tự, ví dụ `D:\kv260_soc`) để tránh giới hạn 260 ký tự của Vivado. Nếu thiếu board definition, cài `xilinx.com:kv260_som:part0:1.4` qua **Tools -> Vivado Store -> Boards**.

- Mở thẳng project đã route: `vivado Vivado/project/project.xpr`
- Hoặc tạo lại project sạch từ Tcl: `vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl`

Quy trình khi sửa RTL IP Real-ESRGAN:
1. Sửa code trong [`ip/realesrgan_x2plus/rtl/`](../ip/realesrgan_x2plus/rtl/) và chạy XSim kiểm tra trước.
2. Chép các file `.v`/`.sv` vừa sửa sang [`Vivado/ip_repo_realesrgan_aes/realesrgan/src/`](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/). Không sửa thư mục `Vivado/ip_repo_realesrgan_aes/aes/` trừ khi chủ đích đổi IP AES.
3. Chạy build tự động (nâng cấp IP, synth, route, cập nhật `Vivado/reports/`, `Vivado/hw_export/` và `kv260_sd_deploy/sd_card_root/system.bit`):

```powershell
$env:VIVADO_JOBS = "16"
vivado -mode batch -nojournal -nolog -source Vivado/upgrade_and_build.tcl
```

Header C và runner PYNQ xem ở [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h), [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h) và [`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py).

## 4. XSim, Đóng gói INT8 & PetaLinux

### Mô phỏng RTL bằng Vivado XSim

```powershell
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --local-bytes 4096 --burst-beats 16
# Truyền --vivado-bin nếu cài Vivado ở thư mục khác:
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --vivado-bin "C:\Xilinx\Vivado\2025.2\bin" --local-bytes 4096
```

### Đóng gói trọng số INT8 & tạo fixture (cần `torch`, `numpy`, `pillow`)

Nguồn mạng FP32 nằm ở [`models/fp32/`](../models/fp32/), script lượng tử hóa ở [`simulation/int8-reference/run.py`](../simulation/int8-reference/run.py), và dữ liệu tham chiếu ở [`ip/realesrgan_x2plus/reference/`](../ip/realesrgan_x2plus/reference/):

```powershell
python ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
python ip/realesrgan_x2plus/pack_x2plus_hw.py fixture --output ip/realesrgan_x2plus/out/fix_custom --width 8 --height 8 --num-rrdb 2
```

### Build lại PetaLinux 2025.2 (chỉ cần khi đổi địa chỉ AXI hoặc DTSI)

Chạy trên máy Linux đã nạp môi trường PetaLinux 2025.2 với [`system-user.dtsi`](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi) và [`build_petalinux_kieu1.sh`](../kv260_sd_deploy/petalinux_kieu1/build_petalinux_kieu1.sh):

```bash
XSA_PATH=/path/to/realesrgan_aes_soc_wrapper.xsa \
DTSI_SRC=/path/to/kv260_sd_deploy/petalinux_kieu1/system-user.dtsi \
OUT_DIR=/path/to/out_sd_boot \
bash kv260_sd_deploy/petalinux_kieu1/build_petalinux_kieu1.sh
```
