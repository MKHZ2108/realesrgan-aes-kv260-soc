# Hướng dẫn Vận hành, Xem Thiết kế, Mô phỏng & Phát triển Thêm

Tài liệu dành cho người nhận repo để: **(1) chạy thử demo ngay trên PC**, **(2) nạp chạy thật trên kit AMD Kria KV260**, **(3) mở & chỉnh sửa thiết kế phần cứng trên Vivado 2025.2**, và **(4) mô phỏng XSim / đóng gói trọng số / build lại Linux**.

---

## Phần 1 — Chạy thử Demo ngay trên PC (Không cần kit KV260)

Ứng dụng demo nằm tại [`kv260_sd_deploy/sd_card_root/demo/`](../kv260_sd_deploy/sd_card_root/demo/) và **chỉ dùng thư viện chuẩn Python 3** (không cần `pip install`, không cần PyTorch/OpenCV).

### 1.1 Chạy Web Dashboard trực quan (`--sim`)

Từ thư mục gốc của repo:

```powershell
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode web --port 8080
```

Mở trình duyệt tại **`http://localhost:8080`**:
- **Tab Khoanh vùng phóng to (ROI Zoom 2× / 4×)**: Chọn 1 trong 6 ảnh toàn cảnh ở `demo/scenes/`, kéo chuột khoanh vùng chữ/biển số nhỏ để đối chiếu **Bicubic** vs **Real-ESRGAN x2plus INT8**.
- **Tab So sánh cả ảnh**: Thử 16 ảnh trong `demo/images/`, bật/tắt AES-256-GCM hoặc thử giả lập tấn công sửa 1-bit ciphertext/key để kiểm chứng cơ chế **chặn AI khi sai GMAC Tag**.
- **Tab Xử lý Video**: Chạy thử các chuỗi frame PNG trong `demo/videos/`.

### 1.2 Chạy Self-Test hoặc Menu CLI trên Terminal

```powershell
# Tự kiểm tra bit-exact Real-ESRGAN (diff_count=0 vs vector_01_golden.raw) + AES-256-GCM TC16
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim --mode selftest

# Mở Menu tương tác [0-5] trên terminal
python kv260_sd_deploy/sd_card_root/demo/kv260_demo.py --sim
```

### 1.3 Công cụ mã hóa / giải mã file `.kvec` trên PC (`pc_aes_tool.py`)

```powershell
cd kv260_sd_deploy/sd_card_root/demo

# Mã hóa một ảnh PNG thành gói AES-256-GCM (.kvec) cho KV260 xử lý
python pc_aes_tool.py encrypt images/01_vector01_plate_112x76.png encrypted_inputs/test_in.kvec

# Giải mã kết quả *_sr2x.kvec từ KV260 trả về PNG rõ nét
python pc_aes_tool.py decrypt output/01_vector01_plate_112x76_sr2x.kvec

# Thử sai key 1-bit (phần mềm sẽ từ chối giải mã)
python pc_aes_tool.py decrypt --wrong-key output/01_vector01_plate_112x76_sr2x.kvec
```

---

## Phần 2 — Chạy thực tế trên Board AMD Kria KV260

1. **Chuẩn bị thẻ nhớ microSD (định dạng `FAT32`)**:
   Copy các mục trong [`kv260_sd_deploy/sd_card_root/`](../kv260_sd_deploy/sd_card_root/) (`BOOT.BIN`, `boot.scr`, `system.bit`, thư mục `demo/`) và tải thêm `image.ub` (~58 MB) từ gói [**`kv260_sd_boot_v1.0.0.zip`** trong mục GitHub Releases (`v1.0.0`)](https://github.com/MKHZ2108/realesrgan-aes-kv260-soc/releases/tag/v1.0.0) vào **thư mục gốc** của thẻ nhớ (`BOOT.BIN`, `image.ub`, `boot.scr`, `system.bit`, `demo/`).
2. **Kết nối KV260**:
   - Gắn thẻ nhớ vào khe SD trên Kria KV260, gạt công tắc boot về chế độ **SD Boot**.
   - Cắm USB UART mở **PuTTY / TeraTerm** tốc độ **`115200 8N1`**.
   - Cắm dây LAN trực tiếp tới laptop (cài IP tĩnh laptop `192.168.137.1`, Subnet `255.255.255.0`).
3. **Khởi chạy trên Console KV260** (đăng nhập `root` / `root` hoặc `petalinux` rồi `sudo su`):

```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd   # nếu là mmcblk1p1 thì đổi tên thiết bị tương ứng
sh /mnt/sd/demo/start.sh
```

Mở trình duyệt trên laptop truy cập **`http://192.168.137.2:8080`** (hoặc chạy CLI bằng `python3 /mnt/sd/demo/kv260_demo.py`). Chi tiết thêm các cờ CLI xem ở [`HUONG_DAN_CHAY.md`](../kv260_sd_deploy/sd_card_root/demo/HUONG_DAN_CHAY.md).

---

## Phần 3 — Mở xem thiết kế, chỉnh sửa RTL & Build lại Bitstream (Vivado 2025.2)

Toàn bộ IP đã được đóng gói sẵn trong [`Vivado/ip_repo_realesrgan_aes/`](../Vivado/ip_repo_realesrgan_aes/) kèm script tái tạo project độc lập (không phụ thuộc bất kỳ đường dẫn máy cũ nào).

### 3.1 Tái tạo Vivado Project & Block Design từ con số 0

> **Lưu ý trên Windows**: Do giới hạn đường dẫn 260 ký tự của Vivado trên Windows, nên đặt thư mục repo ở đường dẫn ngắn (ví dụ `D:\realesrgan-aes-kv260-soc` hoặc `C:\src\realesrgan-aes-kv260-soc`, dưới ~70 ký tự) trước khi chạy Vivado.

Từ thư mục gốc của repo:

```powershell
vivado -mode batch -nojournal -nolog -source Vivado/recreate_vivado_project.tcl
```

Lệnh này tự tạo project tại `Vivado/project/project.xpr` cho chip `xck26-sfvc784-2LV-c`, cấu hình PS KV260 (`pl_clk0 = 100 MHz`, `pl_clk1 = 200 MHz`), gắn `constraints/kv260.xdc`, dựng Block Design `realesrgan_aes_soc`, ánh xạ địa chỉ AXI và chạy `validate_bd_design`. Sau đó bạn mở giao diện đồ họa để xem sơ đồ khối hoặc sửa kết nối:

```powershell
vivado Vivado/project/project.xpr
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

---

## Phần 4 — Mô phỏng Vivado XSim, Đóng gói trọng số & PetaLinux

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

### 4.2 Đóng gói lại trọng số INT8 & tạo fixture mô phỏng mới

Kho chứa sẵn trọng số tham chiếu tại [`ip/realesrgan_x2plus/reference/`](../ip/realesrgan_x2plus/reference/) (`x2plus_int8_reference.zip` và `vector_01.npz`):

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
