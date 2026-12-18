# Kết quả Đo đạc & Kiểm thử Thực tế trên AMD Kria KV260 (Từ Thẻ microSD)

Thư mục này lưu nguyên trạng **bộ số liệu đo đạc phần cứng, nhật ký xác thực mật mã và ảnh kết quả đầu ra** thu được khi chạy trực tiếp trên kit **AMD Kria KV260 (`xck26-sfvc784-2LV-c`)** từ thẻ nhớ microSD.

---

## Cấu hình phần cứng được kiểm chứng

| Thành phần | Giá trị thực tế trên thẻ microSD |
|---|---|
| **Bitstream FPGA (`system.bit`)** | `7,797,838 B` — SHA-256 `e8cfd0f6dbff3a12...` (trùng khớp 100% [`Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit`](../../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper.bit), **IP Real-ESRGAN v1 rev 4, ABI v4**) |
| **Xung nhịp PL đo trên PetaLinux** | `pl0 = 90.91 MHz` (`aes_final_ip_0`) · `pl1 = 166.67 MHz` (`R_ESRGAN_ACCELERATOR`) |
| **Trọng số INT8 (`x2plus_v4.bin`)** | `16,821,328 B` — thời gian nạp từ thẻ nhớ vào DDR4: `45.40 – 46.90 ms` |
| **Kiểm soát an toàn bộ nhớ** | Tự động xóa trắng vùng đệm bản rõ DDR4 (`DDR_LOW Input+Output zeroized = YES`) sau mỗi lần suy luận |
| **Ghi chú dấu thời gian log** | Các mốc `2025-05-29` trong [`bao_cao_so_lieu.txt`](bao_cao_so_lieu.txt) là đồng hồ mặc định khi PetaLinux boot offline không có NTP/pin RTC |

---

## 1. Kết quả Tự Kiểm Tra Bit-Exact Phần Cứng (`SELFTEST`)

- **Real-ESRGAN x2plus INT8 (`vector_01_input.png`, `112×76 -> 224×152`)**:
  - Thời gian chạy FPGA: **`5,150.69 ms`** (`Layer = 351/351`, 1 tile).
  - Đối chiếu golden reference: **`102,144 / 102,144 B`** khớp tuyệt đối (**`Diff = 0`**, **`MaxErr = 0`** — **PASS**).
- **AES-256-GCM Phần cứng (`0xA001_0000`, vector chuẩn NIST TC16)**:
  - `Enc = True` | `Dec = True` | `TamperReject = True` | Tag Hex: `2df7cd675b4f09163b41ebf980a7f638`.
  - Kết luận: **`PASS (DAT 100%)`**.

---

## 2. Bảng Tổng Hợp 9 Ảnh Chạy Thực Tế trên Board (1–6 Tiles, Đầu ra tới HD `1280×720`)

Bảng dưới đây tổng hợp đầy đủ từ [`bao_cao_so_lieu.txt`](bao_cao_so_lieu.txt) và [`summary_metrics.csv`](summary_metrics.csv) (ảnh `06_face.png` được chạy 2 lần liên tiếp để kiểm tra tính ổn định, độ lệch thời gian FPGA chỉ `1.97 ms` ~ `0.0006%`):

| # | Ảnh đầu vào | Kích thước (`In -> Out`) | Số Tile | FPGA AI (`ms`) | AES HW (`ms`) | AES SW ARM (`ms`) | Tăng tốc AES | Độ nét Laplacian | Độ nét Tenengrad | PSNR / SSIM | Kiểm tra 4 Chặng AES & Zeroize |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| 1 | `01_plate.png` *(Bench)* | `112×76 -> 224×152` | 1 | `5,150.2` | `269.2` | — | — | **`+212.2%`** | **`+40.8%`** | — | `OK` · `DDR Zeroize: YES` |
| 2 | `chan_dung.png` | `320×180 -> 640×360` | 2 | `215,697.23` | `1,802.42` | `23,033.61` | **`12.78×`** | **`+399.2%`** | **`+68.8%`** | `29.45 dB` / `0.8285` | `TAG 2700/10800 OK` · `Diff=0` · `Tamper REJECT` |
| 3 | `06_face.png` *(Run 1)* | `320×240 -> 640×480` | 2 | `303,970.78` | `2,432.13` | `30,781.55` | **`12.66×`** | **`+4520.9%`** | **`+429.9%`** | `26.79 dB` / `0.8350` | `TAG 3600/14400 OK` · `Diff=0` · `Tamper REJECT` |
| 4 | `06_face.png` *(Run 2)* | `320×240 -> 640×480` | 2 | `303,968.81` | `2,432.12` | `30,757.21` | **`12.65×`** | **`+4520.9%`** | **`+429.9%`** | `26.79 dB` / `0.8350` | `TAG 3600/14400 OK` · `Diff=0` · `Tamper REJECT` |
| 5 | `07_wide.png` | `512×256 -> 1024×512` | 3 | `493,662.25` | `4,154.04` | `51,989.50` | **`12.52×`** | **`+2035.0%`** | **`+357.7%`** | `22.61 dB` / `0.7655` | `TAG 6144/24576 OK` · `Diff=0` · `Tamper REJECT` |
| 6 | `14_car2.png` | `480×360 -> 960×720` | 4 | `658,216.68` | `5,472.50` | `68,735.80` | **`12.56×`** | **`+3635.3%`** | **`+353.4%`** | `25.70 dB` / `0.8088` | `TAG 8100/32400 OK` · `Diff=0` · `Tamper REJECT` |
| 7 | `anh_chim_mo_4tiles.png` | `496×492 -> 992×984` | 4 | `658,221.51` | `7,638.19` | `97,200.53` | **`12.73×`** | **`+1571.6%`** | **`+73.2%`** | `30.41 dB` / `0.8783` | `TAG 11439/45756 OK` · `Diff=0` · `Tamper REJECT` |
| 8 | `anh_chim_net_4tiles.png` | `472×496 -> 944×992` | 4 | `658,221.50` | `7,340.26` | `92,978.99` | **`12.67×`** | **`+1391.4%`** | **`+24.5%`** | `31.75 dB` / `0.8834` | `TAG 10974/43896 OK` · `Diff=0` · `Tamper REJECT` |
| 9 | `tau_hoa_4tiles.png` | `496×386 -> 992×772` | 4 | `658,223.62` | `6,044.98` | `75,730.92` | **`12.53×`** | **`+51.7%`** | `-50.5%` | `20.75 dB` / `0.4229` | `TAG 8975/35898 OK` · `Diff=0` · `Tamper REJECT` |
| 10 | `chan_dung_net.png` | `640×360 -> 1280×720` | 6 | `987,329.78` | `7,235.86` | `91,689.57` | **`12.67×`** | **`+509.5%`** | **`+46.3%`** | `31.01 dB` / `0.8568` | `TAG 10800/43200 OK` · `Diff=0` · `Tamper REJECT` |

> **Giải thích đặc tính hiệu năng phần cứng theo kích thước tile**:
> - Với tile `112×76` (`01_plate`, Self-Test), toàn bộ activation trung gian nằm gọn trong **`1,310,720 B` (`40` URAM288) on-chip local workspace**, cho thời gian suy luận cực nhanh chỉ **`5.15 giây`**.
> - Khi chia lưới tile lớn hơn (lên tới `256×256` như trong các ca 2–6 tiles), phần activation vượt ngưỡng `1.25 MiB` sẽ tự động chuyển qua cơ chế tràn DDR4 (**DDR workspace fallback**), giúp vẫn suy luận chính xác bất kỳ kích thước ảnh nào đến HD `1280×720` với chi phí thời gian đều đặn (~`164.5 s / tile` ở kích thước tile tối đa).
> - Khối **`aes_final_ip_0`** đạt **tốc độ giải mã + mã hóa nhanh hơn `12.52× – 12.78×`** so với phần mềm AES-GCM chạy trên ARM Cortex-A53 (`45 chu kỳ/block 64B`), với entropy bản mã đạt **`7.9997 – 7.9999 / 8.0000 bit/byte`** và **từ chối 100% gói tin bị sửa 1-bit**.

---

## 3. Ảnh Kết Quả Trực Quan & Cấu Trúc File (`output/`)

Thư mục [`output/`](output/) lưu toàn bộ **36 file đầu ra** cho cả **9 ảnh** (`*_sr2x_decrypted.png`, `*_compare.png`, `*_aes_encrypted.png`, `*_sr2x.kvec`):

### Một số ảnh so sánh trực tiếp (`Input` | `Bicubic 2×` | `KV260 FPGA Real-ESRGAN 2×`)

![So sánh 01_plate](output/01_plate_compare.png)

![So sánh 06_face](output/06_face_compare.png)

![So sánh anh_chim_mo_4tiles](output/anh_chim_mo_4tiles_compare.png)

---

## 4. Tự Giải Mã & Xác Thực Gói `.kvec` Phần Cứng Ngay Trên PC

Bạn có thể dùng công cụ [`pc_aes_tool.py`](../../kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py) để xác thực GMAC Tag và giải mã lại bất kỳ file `*_sr2x.kvec` nào do KV260 tạo ra ngay trên PC (không cần kit):

```powershell
# Giải mã gói .kvec do KV260 tạo ra thành ảnh PNG và kiểm tra toàn bộ GMAC Tag từng block 64B
python kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py decrypt benchmarks/kv260_sd_card_results/output/01_plate_sr2x.kvec verify_01_plate.png

# Thử sai 1-bit khóa -> phần mềm sẽ lập tức báo lỗi xác thực Tag và từ chối xuất ảnh
python kv260_sd_deploy/sd_card_root/demo/pc_aes_tool.py decrypt --wrong-key benchmarks/kv260_sd_card_results/output/01_plate_sr2x.kvec
```
