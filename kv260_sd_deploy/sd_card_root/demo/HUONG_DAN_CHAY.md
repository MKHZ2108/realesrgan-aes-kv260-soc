# Hướng dẫn chạy Demo KV260 (End-to-End Secure Real-ESRGAN + AES-256-GCM)

## Luồng xử lý bảo mật End-to-End
1. **Stage 1 (`encrypted_inputs/*.kvec` $\rightarrow$ IP AES `0xA001_0000`)**: Giải mã + kiểm tra toàn vẹn GMAC Tag trên phần cứng (**nếu sai 1 bit hoặc sai Key sẽ chặn AI ngay lập tức**).
2. **Stage 2 (`IP Real-ESRGAN 0xA000_0000` $\rightarrow$ DDR Zeroize)**: Chạy tăng tốc 352 lớp x2plus INT8, xong xóa trắng buffer rõ trong DDR.
3. **Stage 3 (`IP AES 0xA001_0000` $\rightarrow$ `output/*_sr2x.kvec`)**: Mã hóa lại ảnh kết quả kèm GMAC Tag, xuất ảnh nhiễu `*_aes_encrypted.png` và ảnh đối chiếu `*_compare.png`.

---

## 1. Các lệnh chạy khi boot KV260 (PuTTY: `COM9`, `115200`)

### Bước 1: Đăng nhập & cấp quyền root
```sh
petalinux
sudo su
```

### Bước 2: Gắn thẻ nhớ microSD
```sh
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
```

### Bước 3: Chạy chương trình Menu chính
```sh
python3 /mnt/sd/demo/kv260_demo.py
```

### Bước 4: Tắt máy an toàn trước khi rút thẻ nhớ
```sh
umount /mnt/sd
poweroff
```

---

## 2. Các lệnh chạy nhanh trên KV260

- **Tự kiểm tra mạch (Self-Test Bit-Exact + AES TC16):**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode selftest
  ```
- **Chạy 1 ảnh qua đầy đủ 3 chặng Secure Pipeline:**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode image --source 01_vector01_plate_112x76.png
  ```
- **Chạy bảo mật chặt (chỉ xuất `.kvec` + ảnh nhiễu, không lưu ảnh rõ ghép):**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode image --source 01_vector01_plate_112x76.png --strict-enc
  ```
- **Chạy toàn bộ 16 ảnh / Video clip:**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode bench
  python3 /mnt/sd/demo/kv260_demo.py --mode video --source clip_03_street_240p_320x240
  ```
- **Bật giao diện Web Dashboard (khi có cắm dây LAN qua Router/USB-LAN):**
  ```sh
  sh /mnt/sd/demo/start.sh
  ```
- **Cờ tùy chọn thêm:** `--no-aes` (tắt AES), `--csv` (xuất thêm `benchmark.csv`), `--strict-enc` (chỉ xuất file mã hóa).

---

## 3. Lệnh giải mã / mã hóa trên PC Windows (`pc_aes_tool.py`)

*(Chạy trực tiếp trên Windows trong thư mục `demo` của thẻ nhớ hoặc `D:\OS\Shared_Folder\boot\demo`)*

- **Giải mã file `*_sr2x.kvec` KV260 xuất ra thành ảnh PNG rõ nét để xem:**
  ```powershell
  python pc_aes_tool.py decrypt output\01_vector01_plate_112x76_sr2x.kvec
  ```
- **Thử giải mã bằng sai Key 1-bit (kiểm chứng phần mềm từ chối & không xuất ảnh):**
  ```powershell
  python pc_aes_tool.py decrypt --wrong-key output\01_vector01_plate_112x76_sr2x.kvec
  ```
- **Mã hóa trước 1 ảnh bất kỳ từ PC thành `.kvec` để đưa vào `encrypted_inputs/` cho KV260 xử lý:**
  ```powershell
  python pc_aes_tool.py encrypt images\01_vector01_plate_112x76.png encrypted_inputs\01_vector01_plate_112x76.kvec
  ```

---

## 4. Các chức năng trong Menu `[0-5]`

| Phím | Chức năng | Chi tiết hoạt động |
| :---: | :--- | :--- |
| **`[1]`** | **Board Health + Bit-Exact Self-Test** | Kiểm tra trạng thái FPGA, đọc xung nhịp `clk_pl_0`/`clk_pl_1`, kiểm tra `vector_01` (`102144/102144`, `diff_count: 0`) và `AES-256-GCM TC16`. |
| **`[2]`** | **Choose & Run Single Image** | Chọn 1 ảnh từ `encrypted_inputs/*.kvec`, hỏi có giả lập sửa 1-bit đầu vào để **chặn AI** không (`[y/N]`). In bảng chứng minh 3 chặng Stage 1 -> Stage 2 -> Stage 3 lên PuTTY và lưu `*_sr2x.kvec`, `*_aes_encrypted.png`, `*_compare.png` vào `demo/output/`. |
| **`[3]`** | **Benchmark ALL Images** | Chạy lần lượt 16 ảnh qua 3 chặng bảo mật, lưu kết quả vào `demo/output/` và in bảng tổng hợp lên PuTTY. |
| **`[4]`** | **Choose & Run Video Sequence** | Chọn 1 trong 3 clip ở `demo/videos/`, mã hóa từng frame $\rightarrow$ giải mã $\rightarrow$ AI $\rightarrow$ mã hóa lại, in bảng tổng kết FPS/độ nét. |
| **`[5]`** | **Start Visual Web Dashboard** | Mở web server tại cổng `8080` (`http://<IP>:8080`) gồm 3 tab: **Khoanh vùng phóng to (ROI Zoom 2×/4×)**, **So sánh cả ảnh**, **Xử lý Video**. Bấm `Ctrl+C` để dừng. |
| **`[0]`** | **Exit** | Đóng `/dev/mem` an toàn và thoát chương trình. |
