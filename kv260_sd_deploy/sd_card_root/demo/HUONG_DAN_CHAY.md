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

## 2. Mở giao diện chính ngay trên PuTTY (`[0-6]`)
Chỉ cần một lệnh duy nhất:
```sh
sh /mnt/sd/demo/start.sh
```

Menu chính `[0-6]` gồm 6 chức năng gọn nhẹ:
- **`[1]` Board Health + Bit-Exact Self-Test**: Kiểm tra FPGA, clock `pl0`/`pl1`, `vector_01` Bit-Exact (`102,144/102,144 B`) & AES-256-GCM TC16.
- **`[2]` Run Single Image 4-Stage Pipeline**: Chọn 1 ảnh `.png` + tùy chọn giả lập sửa 1-bit (`[y/N]`) $\rightarrow$ chạy đủ 4 chặng & xuất `*_sr2x_decrypted.png`, `*_compare.png`, `*_sr2x.kvec`, kèm thông số phần cứng (`hw_ms`, `GMAC/s`, `Out kPix/s`, `AES Speedup`).
- **`[3]` FPGA Tile Sweep Benchmark**: Quét kích thước tile trên FPGA qua ngưỡng `1.25 MiB` URAM (`64x64..256x256` — nhanh 5 tile hoặc `full` 11 tile $\rightarrow$ `s/Tile`, `GMAC/s`, `GOPS`, `%Peak`, `GOPS/W`).
- **`[4]` ARM CPU vs FPGA Speedup Benchmark**: Chạy mô hình INT8 (`cpu_int8_bench.c` / NumPy) trên CPU ARM Cortex-A53, kiểm tra Bit-Exact `0 / 102,144 B` và tính `Speedup` trực tiếp so với FPGA.
- **`[5]` Batch Benchmark Images**: Đo `N` hoặc toàn bộ ảnh trong `demo/images/`, xuất bảng PuTTY gọn theo thông số phần cứng & AES-256-GCM.
- **`[6]` Decrypt & Verify .kvec on Board**: Chọn file `.kvec` bất kỳ để giải mã ra PNG ngay trên board (có tùy chọn test sai khóa 1-bit).
- **`[0]` Exit**: Thoát an toàn.

Mọi kết quả tự động xuất vào `demo/output/` (`bao_cao_so_lieu.txt`, `hw_tile_sweep_benchmark.{txt,csv,json}`, `hw_cpu_speedup_benchmark.{txt,csv,json}`).

Tắt board an toàn trước khi rút thẻ nhớ:
```sh
umount /mnt/sd
poweroff
```

---

## 3. Bộ 2 tool chuẩn bị ảnh trên Windows PC (`demo\images\`)
- **Đổi `.jpg`/`.bmp`/`.webp` $\rightarrow$ `.png` (giữ 100% độ phân giải gốc):**
  1. Copy ảnh bất kỳ (ví dụ `xe_cua_toi.jpg`) vào `demo\images\`.
  2. **Nhấp đúp `CHUYEN_ANH_PNG.bat`** *(lưu PNG không nén mất dữ liệu, cất ảnh gốc vào `_originals\`)*.
- **Thu nhỏ ảnh lớn theo số tile chuẩn phần cứng KV260 (`DOWNSCALE_TILE.bat`):**
  1. Nhấp đúp hoặc kéo-thả ảnh lên **`DOWNSCALE_TILE.bat`** $\rightarrow$ chọn số tile mục tiêu (`8, 6, 3, 2, 1` hoặc tùy chỉnh px).
  2. Chạy trên KV260 bằng cách chọn mục **`[2]`** trong `sh /mnt/sd/demo/start.sh`.

---

## 4. Tùy chọn dòng lệnh nhanh (khi cần chạy thẳng không qua menu)
```sh
python3 /mnt/sd/demo/kv260_demo.py --mode selftest
python3 /mnt/sd/demo/kv260_demo.py --mode image --source 1
python3 /mnt/sd/demo/kv260_demo.py --mode sweep --tiles 64x64,112x76,128x128,160x160,256x256
python3 /mnt/sd/demo/kv260_demo.py --mode cpu --cpu-tiles 112x76 --cpu-rrdb 23 --cpu-threads 4
python3 /mnt/sd/demo/kv260_demo.py --mode bench --limit 3
python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --source 1
python3 /mnt/sd/demo/kv260_demo.py --mode decrypt --wrong-key --source 1
```

---

## 5. Danh sách 16 ảnh mẫu trong `demo/images/`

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
