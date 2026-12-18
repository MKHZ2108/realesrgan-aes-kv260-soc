# Hướng dẫn Vận hành, Xem Thiết kế, Mô phỏng & Phát triển Thêm

Tài liệu dành cho người nhận repo để: **(1) chạy thử demo & benchmark trên PC**, **(2) nạp chạy thật trên kit AMD Kria KV260**, **(3) mở project Vivado 2025.2 / chỉnh sửa RTL / build lại Bitstream**, và **(4) mô phỏng XSim / lượng tử hóa / build lại PetaLinux**.

---

## Phần 1 — Chạy thử Demo & Benchmark ngay trên PC (Không cần kit KV260)

Ứng dụng demo nằm tại [`kv260_sd_deploy/sd_card_root/demo/`](../kv260_sd_deploy/sd_card_root/demo/) và **chỉ dùng thư viện chuẩn Python 3** (không cần `pip install`, không cần PyTorch/OpenCV).

### 1.1 Menu tương tác `[0-6]` & Các chế độ CLI (`--sim`)

Từ thư mục gốc của repo:

```powershell
# Mở Menu tương tác [0-6] trên Terminal
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim
```

Hoặc gọi thẳng từng chức năng qua CLI:

```powershell
# [1] Tự kiểm tra bit-exact Real-ESRGAN (diff_count=0 vs vector_01_golden.raw) + AES-256-GCM TC16
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest

# [2] Chạy 1 ảnh qua đủ 4 chặng bảo mật (dùng số 1..16 hoặc tên ngắn, ví dụ 01_plate)
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode image --source 1

# [3] FPGA Tile Sweep Benchmark (quét kích thước tile qua ngưỡng 1.25 MiB = 40 URAM288)
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode sweep --tiles 64x64,112x76,128x128,160x160,256x256

# [4] CPU vs FPGA Speedup Benchmark (C99/OpenMP cpu_int8_bench.c, NumPy, hoặc Pure Python ABI v4)
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode cpu --cpu-tiles 112x76 --cpu-rrdb 1 --cpu-threads 4
# (Hoặc chạy trực tiếp hw_benchmark.py để chọn backend: --cpu-backend auto|c|numpy|python)

# [5] Batch Benchmark N ảnh đầu trong demo/images/
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode bench --limit 3

# [6] Giải mã trực tiếp file .kvec trong demo/output/ (thêm --wrong-key để test từ chối sai khóa)
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode decrypt --source 1
```

### 1.2 Công cụ mã hóa / giải mã file `.kvec` độc lập trên PC (`pc_aes_tool.py`)

```powershell
cd kv260_sd_deploy/sd_card_root/demo

# Mã hóa một ảnh PNG thành gói AES-256-GCM (.kvec)
python pc_aes_tool.py encrypt images/01_plate.png output/01_plate_in.kvec

# Giải mã kết quả *_sr2x.kvec từ KV260/Sim trả về PNG rõ nét
python pc_aes_tool.py decrypt output/01_plate_sr2x.kvec

# Thử sai key 1-bit (phần mềm sẽ từ chối giải mã)
python pc_aes_tool.py decrypt --wrong-key output/01_plate_sr2x.kvec
```

### 1.3 Công cụ xử lý ảnh cho KV260 trên Windows & báo cáo tự động

- Trong [`kv260_sd_deploy/sd_card_root/demo/images/`](../kv260_sd_deploy/sd_card_root/demo/images/) có sẵn 2 tiện ích nhấp đúp / kéo-thả trên Windows:
  - **`CHUYEN_ANH_PNG.bat` (`convert_to_png.py`)**: Tự chuyển `.jpg`/`.bmp`/`.webp` trong thư mục ảnh thành `.png` không nén giữ nguyên độ phân giải gốc (cất ảnh gốc vào `_originals/`).
  - **`DOWNSCALE_TILE.bat` (`downscale_tile.py`)**: Thu nhỏ ảnh lớn theo số tile phần cứng KV260 (`8, 6, 3, 2, 1` tile — tối đa 1 tile `256×256` để chạy nhanh ~5–35s/ảnh).
- Mọi kết quả đo đạc tự động lưu vào `demo/output/` (`bao_cao_so_lieu.txt`, `hw_tile_sweep_benchmark.{txt,csv,json}`, `hw_cpu_speedup_benchmark.{txt,csv,json}`).

### 1.4 Xem trình mô phỏng luồng dữ liệu tương tác (không cần cài phần mềm)

Mở trực tiếp file [`docs/mo-phong-luong-du-lieu/index.html`](mo-phong-luong-du-lieu/index.html) bằng trình duyệt bất kỳ để xem minh họa kiến trúc xử lý tile & bộ nhớ URAM/DDR của Real-ESRGAN x2plus, cùng các sơ đồ PNG/SVG trong [`docs/so-do-luong-du-lieu/`](so-do-luong-du-lieu/).

---

## Phần 2 — Chạy thực tế trên Board AMD Kria KV260

1. **Chuẩn bị thẻ nhớ microSD (định dạng `FAT32`)**:
   Copy các mục trong [`kv260_sd_deploy/sd_card_root/`](../kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, thư mục `demo/`) và tải thêm `image.ub` (~58 MB) từ gói [**`kv260_sd_boot_v1.0.0.zip`** trong mục GitHub Releases (`v1.0.0`)](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) vào **thư mục gốc** của thẻ nhớ (`BOOT.BIN`, `image.ub`, `boot.scr`, `system.bit`, `demo/`).
2. **Kết nối KV260**:
   - Gắn thẻ nhớ vào khe SD trên Kria KV260, gạt công tắc boot về chế độ **SD Boot**.
   - Cắm USB UART mở **PuTTY / TeraTerm** tốc độ **`115200 8N1`**.
3. **Khởi chạy trên Console KV260** (đăng nhập `root` / `root` hoặc `petalinux` rồi `sudo su`):

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd   # nếu là mmcblk1p1 thì đổi tên thiết bị tương ứng
sh /mnt/sd/demo/start.sh
```

> Trong `start.sh`, bạn dùng trực tiếp Menu `[0-6]` trên PuTTY (bao gồm Self-Test, 4-Stage Pipeline, Tile Sweep, ARM CPU Speedup, Batch Images, Decrypt `.kvec`). Khi tắt board nhớ chạy `umount /mnt/sd && poweroff`. Chi tiết xem ở [`HUONG_DAN_CHAY.md`](../kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md).

### 2.1 Bộ số liệu & ảnh kết quả chạy thực tế trên KV260 đã lưu sẵn

- Toàn bộ số liệu chạy trực tiếp trên board KV260 (từ thẻ microSD thực tế) đã được lưu lại tại [`benchmarks/kv260_sd_card_results/README.md`](../benchmarks/kv260_sd_card_results/README.md), kèm log gốc [`bao_cao_so_lieu.txt`](../benchmarks/kv260_sd_card_results/bao_cao_so_lieu.txt), bảng tổng hợp [`summary_metrics.csv`](../benchmarks/kv260_sd_card_results/summary_metrics.csv) và **36 file đầu ra** cho 9 ảnh (lên tới HD `1280×720`, tốc độ AES phần cứng nhanh hơn ARM Cortex-A53 **`12.52× – 12.78×`**).
- Bạn có thể thử giải mã và kiểm tra GMAC Tag bất kỳ gói `*_sr2x.kvec` nào do KV260 tạo ra ngay trên PC:
  ```powershell
  python kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py decrypt benchmarks/kv260_sd_card_results/output/01_plate_sr2x.kvec 01_plate_verify.png
  ```

---

## Phần 3 — Mở xem thiết kế, chỉnh sửa RTL & Build lại Bitstream (Vivado 2025.2)

Toàn bộ **Vivado Project (`Vivado/project/project.xpr`)**, **Block Design (`realesrgan_aes_soc.bd`)**, **IP Catalog (`Vivado/ip_repo_realesrgan_aes/`)**, **Báo cáo hậu thực thi (`impl_2/*.rpt`)** và script tái tạo độc lập đã được đóng gói đầy đủ.

### 3.1 Mở Vivado Project có sẵn hoặc tái tạo từ đầu

> **Lưu ý trên Windows**: Do giới hạn đường dẫn 260 ký tự của Vivado trên Windows, hãy clone repo ở đường dẫn ngắn (ví dụ `D:\realesrgan-aes-kv260-soc` hoặc `C:\src\realesrgan-aes-kv260-soc`, dưới ~70 ký tự) trước khi mở Vivado. Nếu máy chưa cài sẵn Board Definition `xilinx.com:kv260_som:part0:1.4`, mở Vivado `Tools -> Vivado Store -> Boards` để tải Kria KV260 SOM.

- **Mở trực tiếp project đã route (khuyên dùng để xem Block Design, sơ đồ mạch, báo cáo `impl_2`, hoặc chỉnh sửa IP)**:
  ```powershell
  vivado Vivado/project/project.xpr
  ```
  *(Khi bạn bấm `Generate Block Design` hoặc `Run Synthesis` lần đầu, Vivado sẽ tự tái sinh bộ nhớ cache OOC trong `project.cache` từ `.bd` và 6 file `.xci` có sẵn).*

- **Hoặc tái tạo sạch hoàn toàn Project & Block Design bằng 1 lệnh Tcl (0 phụ thuộc ngoài)**:
  ```powershell
  vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl
  ```

### 3.2 Quy trình chỉnh sửa RTL Real-ESRGAN và Build Bitstream + XSA mới

1. Chỉnh sửa mã RTL trong [`ip/realesrgan_x2plus/rtl/`](../ip/realesrgan_x2plus/rtl/).
2. Chạy mô phỏng XSim trước để kiểm tra logic (xem Phần 4.1).
3. Chép các file `.v` / `.sv` vừa sửa từ `ip/realesrgan_x2plus/rtl/` sang [`Vivado/ip_repo_realesrgan_aes/realesrgan/src/`](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/).
   > **Lưu ý quan trọng**: Không chỉnh sửa các file trong `Vivado/ip_repo_realesrgan_aes/aes/` nếu không có chủ đích thay đổi lõi mật mã; script build mặc định chỉ làm mới checksum cho IP `realesrgan`.
4. Chạy build tự động toàn bộ (cập nhật IP checksum → nâng cấp IP trong BD → tổng hợp → Place & Route → xuất `.bit`, `.xsa`, `.hwh`, báo cáo timing/tài nguyên và cập nhật `sd_card_root/system.bit`):

```powershell
# Tùy chọn số luồng CPU qua VIVADO_JOBS (mặc định 16)
$env:VIVADO_JOBS = "16"
vivado -mode batch -nojournal -nolog -source Vivado/upgrade_and_build.tcl
```

Kết quả build mới sẽ tự động cập nhật vào:
- `Vivado/reports/build_rev4_*.rpt`
- `Vivado/hw_export/realesrgan_aes_soc_wrapper.xsa` & `realesrgan_aes_soc.hwh`
- `kv260_sd_deploy/sd_card_root/system.bit`

### 3.3 Lập trình C / C++ Bare-metal, Linux Userspace hoặc PYNQ

- **C Register Headers**: [`handover/realesrgan_regs.h`](../handover/realesrgan_regs.h) (`0xA000_0000`, thuần v1 CSR `0x00..0x3C`, `1,310,720 B` local workspace) và [`handover/aes_gcm_regs.h`](../handover/aes_gcm_regs.h) (`0xA001_0000`).
- **PYNQ Python Runner**: [`ip/realesrgan_x2plus/run_board.py`](../ip/realesrgan_x2plus/run_board.py) (chỉ cần ghép `realesrgan_aes_soc_wrapper.bit` + `realesrgan_aes_soc.hwh` cùng tên gốc).

---

## Phần 4 — Mô phỏng Vivado XSim, Hiệu chuẩn / Đóng gói INT8 & PetaLinux

### 4.1 Mô phỏng kiểm chứng RTL bằng Vivado XSim

Bộ testbench toàn chip [`ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv`](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv) kiểm tra đầy đủ giao thức AXI4-Lite CSR, AXI4 Master DMA 64-bit, bộ đệm URAM nội bộ và đối chiếu từng byte ảnh đầu ra:

```powershell
# Tự động tìm xvlog/xelab/xsim trên PATH hoặc thư mục Vivado 2025.2 mặc định
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --burst-beats 64 --positive-only

# Chạy cả các ca kiểm thử lỗi cấu hình (negative tests) trên cấu hình 4096 B URAM
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --local-bytes 4096 --burst-beats 16

# Nếu Vivado cài ở đường dẫn khác, truyền thêm --vivado-bin:
python ip/realesrgan_x2plus/tb/run_xsim_hw.py --vivado-bin "C:\Xilinx\Vivado\2025.2\bin" --local-bytes 4096
```

### 4.2 Hiệu chuẩn INT8, đóng gói lại trọng số & tạo fixture mô phỏng mới

- Mã nguồn mạng FP32 (`models/fp32/rrdbnet_arch.py`, `model.py`) và script hiệu chuẩn lượng tử hóa INT8 (`simulation/int8-reference/run.py`) đều đi kèm trong repo.
- Kho chứa sẵn gói tham chiếu đã hiệu chuẩn tại [`ip/realesrgan_x2plus/reference/`](../ip/realesrgan_x2plus/reference/) (`x2plus_int8_reference.zip` và `vector_01.npz`):

```powershell
# Cần cài numpy, pillow, torch
python ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
python ip/realesrgan_x2plus/pack_x2plus_hw.py fixture --output ip/realesrgan_x2plus/out/fix_custom --width 8 --height 8 --num-rrdb 2
```

### 4.3 Build lại PetaLinux 2025.2 (chỉ cần khi đổi địa chỉ AXI hoặc PS config)

Khi thay đổi XSA (ví dụ thêm IP mới hoặc đổi DDR reserved pool trong [`system-user.dtsi`](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi)), chạy trên máy Linux đã cài **PetaLinux 2025.2**:

```bash
XSA_PATH=/path/to/realesrgan_aes_soc_wrapper.xsa \
DTSI_SRC=/path/to/kv260_sd_deploy/petalinux_kieu1/system-user.dtsi \
OUT_DIR=/path/to/out_sd_boot \
bash kv260_sd_deploy/petalinux_kieu1/build_petalinux_kieu1.sh
```

Sau khi build xong, copy 4 file đầu ra (`BOOT.BIN`, `boot.scr`, `image.ub`, `system.bit`) vào `kv260_sd_deploy/sd_card_root/` và chép lên thẻ nhớ microSD.
