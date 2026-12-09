# Hướng dẫn chạy Demo KV260 (PNG Input -> SW/HW AES-256-GCM <-> Real-ESRGAN FPGA)

## Luồng xử lý 4 chặng ngay trên board KV260
- Đầu vào chỉ cần là **ảnh `.png` bình thường** trong `demo/images/` (không cần chuẩn bị trước file mã hóa).
1. **Stage 1 (`PNG -> Board SW AES Encrypt -> HW AES Decrypt 0xA001_0000`)**: Board tự mã hóa ảnh bằng phần mềm (kèm Nonce ngẫu nhiên), sau đó đẩy sang IP AES phần cứng giải mã + kiểm tra toàn vẹn GMAC Tag (**nếu sai 1 bit sẽ chặn AI ngay**).
2. **Stage 2 (`IP Real-ESRGAN 0xA000_0000 -> DDR Zeroize`)**: Tăng tốc 352 lớp x2plus INT8, xong xóa trắng buffer rõ trong DDR.
3. **Stage 3 (`IP AES Encrypt -> output/*_sr2x.kvec`)**: IP AES mã hóa lại ảnh kết quả kèm GMAC Tag (`*_sr2x.kvec` + ảnh nhiễu `*_aes_encrypted.png`).
4. **Stage 4 (`Board SW AES Decrypt -> output/*_sr2x_decrypted.png`)**: Board tự giải mã lại thành ảnh PNG rõ nét để bạn mở xem trực tiếp.

---

## 1. Khởi động & gắn thẻ nhớ (PuTTY: `COM9`, `115200`)
```sh
petalinux
sudo su
mkdir -p /mnt/sd && mount /dev/mmcblk0p1 /mnt/sd
```

## 2. Bộ 2 tool xử lý ảnh ngay trong `demo\images\` (trên Windows PC)
- **Đổi `.jpg`/`.bmp`/`.webp` $\rightarrow$ `.png` (giữ 100% độ phân giải gốc):**
  1. Copy ảnh bất kỳ (ví dụ `xe_cua_toi.jpg`) vào `demo\images\`.
  2. **Nhấp đúp `CHUYEN_ANH_PNG.bat`** *(lưu PNG không nén mất dữ liệu, giữ nguyên 100% độ phân giải gốc, cất ảnh gốc vào `_originals\`)*.
- **Thu nhỏ ảnh lớn xuống đúng 1 tile (`<= 256×256 px`, chạy nhanh ~10–35s trên KV260):**
  - **Cách 1 (Kéo-thả):** Kéo thẳng 1 hoặc nhiều ảnh (`.png`/`.jpg`) thả lên **`DOWNSCALE_1_TILE.bat`** $\rightarrow$ tự tạo `<tên>_1tile.png` giữ đúng tỉ lệ khung hình.
  - **Cách 2 (Nhấp đúp):** Nhấp đúp **`DOWNSCALE_1_TILE.bat`** để chọn số ảnh cần thu nhỏ (hoặc gõ `all`), chọn kích thước tối đa (`256` / `192` / `160`), tạo bản `*_1tile.png` hoặc thay thế bản gốc (có sao lưu vào `_originals_fullsize\`).
- **Chạy ảnh mới trên KV260:**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode image --source xe_cua_toi
  ```
  *(Mọi số liệu đo đạc sau mỗi lần chạy tự động lưu vào **`demo/output/bao_cao_so_lieu.txt`** để viết báo cáo).*

## 3. Lệnh chạy siêu ngắn trên KV260 (gõ số `1..16` hoặc tên ngắn!)
- **Mở Menu tương tác `[0-6]`:**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py
  ```
- **Tự kiểm tra mạch (`vector_01` + `AES TC16`):**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode selftest
  ```
- **Chạy 1 ảnh qua đủ 4 chặng (tự xuất luôn `*_sr2x_decrypted.png`):**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode image --source 1
  python3 /mnt/sd/demo/kv260_demo.py --mode image --source 2
  python3 /mnt/sd/demo/kv260_demo.py --mode image --source 03_cat
  ```
- **Benchmark nhiều ảnh (ví dụ 2 ảnh đầu hoặc 3 ảnh đầu):**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode bench --limit 2
  python3 /mnt/sd/demo/kv260_demo.py --mode bench --limit 3
  ```
- **Giải mã riêng 1 file `.kvec` trên board (`--wrong-key` để test sai khóa):**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --source 1
  python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --wrong-key --source 1
  ```
- **Chạy Video hoặc Web Dashboard LAN:**
  ```sh
  python3 /mnt/sd/demo/kv260_demo.py --mode video --source 3
  sh /mnt/sd/demo/start.sh
  ```
- **Tắt an toàn trước khi rút thẻ nhớ:**
  ```sh
  umount /mnt/sd
  poweroff
  ```

---

## 4. Danh sách 16 ảnh mẫu trong `demo/images/`

| Số | Tên file | Kích thước | Ghi chú |
| :---: | :--- | :---: | :--- |
| `1` | `01_plate.png` | `112×76` | Biển số chuẩn (`vector_01`, ~5s) |
| `2` | `02_sample.png` | `179×179` | Ảnh mẫu Real-ESRGAN (~17s) |
| `3` | `03_cat.png` | `320×240` | Lông mèo 240p (~80s) |
| `4` | `04_car.png` | `320×240` | Xe ô tô 240p |
| `5` | `05_moto.png` | `320×240` | Xe máy 240p |
| `6` | `06_face.png` | `320×240` | Chân dung 240p |
| `7` | `07_wide.png` | `512×256` | Ảnh rộng |
| `8` | `08_night.png` | `320×240` | Ban đêm nhiễu |
| `9` | `09_gray.png` | `480×351` | Ảnh xám Real-ESRGAN |
| `10` | `10_hway.png` | `480×360` | Cao tốc OpenALPR |
| `11` | `11_park.png` | `480×360` | Bãi xe OpenALPR |
| `12` | `12_cafe.png` | `480×360` | Cà phê tĩnh vật |
| `13` | `13_astro.png` | `480×360` | Phi hành gia |
| `14` | `14_car2.png` | `480×360` | Xe ô tô góc cận |
| `15` | `15_ost.png` | `448×360` | Phong cảnh OST009 |
| `16` | `16_small.png` | `220×220` | Ảnh nhỏ vừa (~26s) |

---

## 5. Chức năng Menu `[0-6]`
- **`[1]` Self-Test**: Kiểm tra FPGA, clock, `vector_01` Bit-Exact (`102144/102144`) & AES TC16.
- **`[2]` Single Image**: Chọn 1 ảnh `.png` + chọn thử sửa 1-bit (`[y/N]`) $\rightarrow$ chạy đủ 4 chặng & xuất PNG giải mã.
- **`[3]` Benchmark Images**: Đo `N` ảnh, in bảng & khung `TONG KET BENCHMARK`.
- **`[4]` Video Sequence**: Chạy 1 trong 3 clip video (`1..3`).
- **`[5]` Web Dashboard**: Giao diện trình duyệt qua LAN (cổng `8080`, hỗ trợ khoanh vùng ROI 2×/4×).
- **`[6]` Decrypt .kvec on Board**: Chọn file `.kvec` bất kỳ để giải mã ra PNG trực tiếp trên board.
- **`[0]` Exit**: Thoát an toàn.
