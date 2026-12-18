# Rà soát RTL IP Real-ESRGAN x2plus

ABI v4 · KV260

## Rà soát revision 4 ngày 09/12/2026

Đã rà đủ 11 file RTL và đối chiếu sáu file thay đổi với output products revision 3. Qua rà mã và các ca chạy bên dưới, chưa phát hiện lỗi logic, lệch độ rộng cổng hoặc khai báo dư cần sửa ở luồng chạy hợp lệ. **Block Design vẫn ở revision 3**, nên kết quả mô phỏng revision 4 chưa xác nhận được bản chạy trên KV260. Phần AES có 10/10 file trùng với bản sinh từ Block Design. [Danh sách RTL](../ip/realesrgan_x2plus/rtl/rtl_sources.f) · [Revision IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml#L1716) · [Revision Block Design](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1476)

### Kiểm tra các phần vừa sửa

| Phần | Kết quả rà |
|---|---|
| Conv Engine và Conv Banks | FSM mới chỉ đổi `w_hi` khi nhận dữ liệu. Mỗi word weight 128 bit vẫn ghép từ hai phản hồi 64 bit và ghi sau nửa cao. Bank 2 và 3 dùng chung địa chỉ đọc, với hai bank dữ liệu riêng. Địa chỉ đầu tile cũng dùng chung biểu thức cho hai nơi có cùng offset. [Nạp weight](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L313) · [Địa chỉ tile](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L496) · [Hai bank](../ip/realesrgan_x2plus/rtl/esrgan_conv_banks.sv#L61) |
| Conv Engine và SIMD | Lấy lát 32 bit ở lane 5–7 có thể cho `X` ở các byte nằm ngoài word trong mô phỏng. `fill_step` và `up_step` giới hạn số byte theo phần còn lại của word. Conv chỉ bật ghi ở bank thuộc phạm vi đó, còn SIMD giới hạn dữ liệu sao chép theo `up_dup_total` và ghi theo `WSTRB`. Các byte RGB và byte đệm đều được so bằng `!==` trong hai ca ảnh. [Giới hạn Conv](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L504) · [Mask bank](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L585) · [Giới hạn SIMD](../ip/realesrgan_x2plus/rtl/esrgan_simd_unit.sv#L172) · [So sánh đầu ra](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L555) |
| Controller và CSR | Các alias workspace đã bỏ trỏ tới đúng các slot còn dùng. `mem_req_read_limit` vẫn lấy `model_limit` cho đọc tham số và giới hạn riêng cho RGB vào. Ghi cờ IRQ trực tiếp giữ hành vi báo hoàn tất và xóa cờ. Kiểm tra cho thấy IRQ đợi phản hồi ghi cuối và vùng đệm ảnh vẫn nguyên vẹn. [Điều phối ADD](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L363) · [Giới hạn đọc](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L395) · [IRQ CSR](../ip/realesrgan_x2plus/rtl/esrgan_csr.sv#L186) · [Kiểm tra IRQ](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L218) |
| DMA | Cổng dữ liệu vẫn là 64 bit. `limit_rem_words` 29 bit đủ biểu diễn số word từ hiệu hai địa chỉ 32 bit. `ARLEN` mã hóa đúng cả burst 256 beat. Controller chặn vùng model, workspace, ảnh vào và ảnh ra chồng nhau. Ghi DDR spill vẫn vô hiệu cache workspace nếu cùng word. Testbench kiểm tra mọi giao dịch ghi DDR đều có ít nhất một byte bật strobe. [DMA](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L142) · [Kiểm tra vùng nhớ](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L537) · [Địa chỉ driver](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L63) · [Kiểm tra strobe](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L162) |

Revision 4 bỏ watchdog của trạng thái `S_R_DRAIN`. Nếu phía trả dữ liệu gửi đủ số beat nhưng thiếu `RLAST`, DMA sẽ đợi đến khi nhận `RLAST` hoặc reset. Đây là khác biệt ở đường phục hồi khi phản hồi AXI sai. Các ca vận hành dùng phản hồi có `RLAST` đúng, kể cả hồi quy với `SLVERR`. [FSM DMA](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L345)

### Ca test và kết quả

Vivado 2025.2 biên dịch và elaborate đủ 11 file cùng testbench. Hai ca ảnh dùng fixture rút từ model triển khai, giữ RRDB đầu tiên và phần cuối với trọng số đã huấn luyện. Đầu ra tham chiếu tính bằng NumPy từ graph export. Địa chỉ RGB trong testbench lệch biên word theo ABI, còn stride 200/400 của ca 66×4 theo đúng cách driver canh hàng. [Testbench](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L343) · [ABI](../ip/realesrgan_x2plus/ABI.md#L48) · [Driver](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L383)

| Ca | Lý do chọn | Kết quả |
|---|---|---|
| ROI 66×4, local workspace 1.310.720 B, burst 64 | Bề rộng đi qua biên tile 32 ở nhánh LR. Nhánh HR cao 8 đi qua biên tile 6. Dung lượng local và burst theo cấu hình BD. | **PASS**. Khớp 3.168 byte RGB và 28 byte đệm. DDR nhận đúng 3.168 byte ghi ảnh, workspace 173.184 B nằm gọn trong URAM. 2.323.892 chu kỳ mô phỏng. |
| ROI 5×3, local workspace 4.096 B, burst 64 | Workspace 15.744 B cố ý vượt ngưỡng local để chạy nhanh nhánh spill DDR mà ảnh lớn cũng dùng trên board. | **PASS**. Khớp 180 byte RGB và 25 byte đệm. Ghi DDR gồm cả workspace spill. Job hợp lệ mất 838.078 chu kỳ mô phỏng. Bộ hồi quy CSR, cấu hình/header sai, phản hồi lỗi AXI và reset giữa job cũng qua. |
| DMA đọc model tại `0x6C000000`, burst 64 và 256 | Kiểm trực tiếp phép mã hóa `ARLEN`, biên 4 KiB, giới hạn model và hit cache. Burst 64 là cấu hình SoC, 256 là biên trên của tham số IP. | **PASS**. Đọc đầu 4 beat, đọc đủ 64/256 beat, cắt còn 60/252 beat trước biên trang, đọc 3 beat cuối model. Đọc trúng cache không phát AR. Địa chỉ và `ARLEN` giữ ổn định khi `ARREADY` chậm. |

### Tích hợp KV260

IP repo revision 4 khớp SHA-256 với toàn bộ RTL nguồn. Output products của Block Design revision 3 còn khác ở `esrgan_csr.sv`, `esrgan_dma_mem.sv`, `esrgan_conv_banks.sv`, `esrgan_conv_engine.sv`, `esrgan_simd_unit.sv` và `esrgan_ctrl.sv`. `system.bit` trong gói SD trùng SHA-256 với bitstream trong XSA ngày 07/12/2026. Cần nâng IP trong Block Design, sinh lại output products và build bitstream để xác minh revision 4 trên board. Lượt rà chưa chạy model đầy đủ 23 RRDB, synthesis, place and route hoặc thử board. Chỉ cập nhật báo cáo Markdown. [IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml#L1716) · [Block Design](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1476) · [Bitstream trên SD](../kv260_sd_deploy/sd_card_root/system.bit)

## Xác minh sau khi chặn concat ở lớp một nguồn ngày 08/12/2026

### Kiểm tra RTL và bộ đọc model

- RTL đã kiểm tra cả hai chiều. Với `Cin <= 64`, chỉ `concat_shift=0` hợp lệ. Với `Cin > 64`, cần shift trong `1..31`. Điều kiện mới vẫn giữ kiểm tra ba trường shift và đi qua nhánh `ERR_MODEL=3`. `xvlog` và `xelab` Vivado 2025.2 qua với đầy đủ 11 file RTL và testbench hiện tại. [RTL](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L247) · [ABI](../ip/realesrgan_x2plus/ABI.md#L32)
- Bộ đọc Python qua 15 ca kết hợp `Cin=12,64,96` với shift `0,1,31,32,255`. Bộ đọc duyệt đủ 351 Conv và 93 Residual Add của model 23 RRDB, dừng đúng cuối gói. Kết quả đóng gói lại bằng hàm của dự án vẫn trùng từng byte với file triển khai 16.821.328 byte. [Bộ đọc Python](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L244) · [Model triển khai](../kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin)

### Hồi quy XSim

Testbench gốc đã chạy hết bộ hồi quy với địa chỉ model `0x1000`, burst 256 beat và local workspace 4 KiB. Bản sao testbench dừng sau ca 2d cũng qua. Kết quả xác nhận tình huống từng báo `DONE` với RGB sai nay bị chặn trước khi xong lớp đầu tiên. [Testbench](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L467)

| Ca | Kết quả |
|---|---|
| `conv_first`, `Cin=12`, `concat_shift=1` | `ERROR_CODE=3`, `LAYER_INDEX=0`. |
| Conv thứ hai của RDB, `Cin=96`, `concat_shift=0` | `ERROR_CODE=3`, `LAYER_INDEX=2`. |
| Residual Add, `add_shift=32` | `ERROR_CODE=3`, `LAYER_INDEX=6`. |
| ROI 5×3, model huấn luyện 1 RRDB, header hợp lệ | PASS, khớp 180 byte RGB và 25 byte đệm stride sau 834.688 chu kỳ. |

### Block Design và bitstream

Cả **11/11 file** nguồn và IP repo đã khớp SHA-256 từng byte. Fileset tổng hợp và mô phỏng có đủ 11 file và đúng loại HDL. IP repo là **revision 3**. Block Design đã lưu vẫn là **revision 2**, `ipshared/7c80/src` còn 5 file cũ, và bitstream `impl_2` vẫn mang ngày 07/12/2026. Chưa có synthesis, place and route hoặc bitstream của revision mới. Lượt này cập nhật báo cáo, giữ nguyên RTL và project Vivado. [IP đóng gói](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml#L1716) · [Block Design](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1476) · [Nguồn synthesis của build đã lưu](../Vivado/project/project.runs/realesrgan_aes_soc_synth/runme.log#L46)

## Kiểm tra trước khi chặn concat ở lớp một nguồn

Đã kiểm tra các mục mới trong phần cập nhật của người sửa. Packer đã sửa trường hợp shift bằng 0 khi bật Leaky ReLU hoặc Concat. RTL đã chặn lớp nhiều nguồn có `concat_shift=0`. Còn trường hợp ngược lại ở lớp một nguồn và phần đồng bộ build Vivado.

### Phát hiện còn lại

| Ưu tiên | Phát hiện | Hướng xử lý |
|---|---|---|
| Cao trước khi nạp board | **Block Design vẫn ở revision 2.** IP repo là revision 3. Cả 11 file RTL khớp nội dung giữa nguồn và IP repo. Bảy file khớp SHA-256 trực tiếp, bốn file IP repo thiếu newline cuối file. Output products BD vẫn chứa 5 file cũ gồm Top, DMA, Controller, Conv Engine và MAC Array. Bitstream `impl_2` vẫn mang ngày 07/12/2026. [Block Design](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1476) · [Revision IP](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml#L1716) | Nâng IP của BD, tạo lại output products rồi chạy synthesis và implementation trước khi dùng bitstream mới. |
| Vừa | **Lớp một nguồn vẫn nhận `concat_shift=1..31`.** ABI ghi `concat_shift=0` cho lớp một nguồn có `Cin <= 64`. RTL và `HardwareModel._read_conv` hiện chỉ bắt trường hợp `Cin > 64` với shift bằng 0. Nếu header của lớp một nguồn mang giá trị khác 0, RTL bật nhánh scale bằng `concat_mul0`. Khi hệ số này bằng 0, dữ liệu đầu vào Conv qua nhánh đó thành 0. XSim xác nhận IP báo `DONE` và `ERROR_CODE=0` khi chỉ đổi `concat_shift` của `conv_first` từ 0 thành 1. Byte RGB đầu ra đầu tiên đổi từ `0x59` thành `0x00`. Packer với graph huấn luyện chuẩn tạo trường này bằng 0 ở các lớp một nguồn. [ABI](../ip/realesrgan_x2plus/ABI.md#L32) · [Bộ đọc Python](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L244) · [Kiểm tra RTL](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L247) · [Chọn dữ liệu đã scale](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L588) · [Kiểm tra DONE, mã lỗi và RGB](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L541) | Kiểm tra cả hai chiều ở bộ đọc Python và RTL. Lớp một nguồn nhận shift 0, lớp nhiều nguồn nhận 1–31. Bổ sung ca yêu cầu `ERROR_CODE=3` cho header sai ở lớp một nguồn. |

### Kết quả đối chiếu các mục đã sửa

- **Packer và bộ đọc model.** Các hàm Python/NumPy từ chối shift 0 và 32 khi bật Leaky ReLU hoặc Concat, chấp nhận biên 1 và 31, và giữ shift 0 hợp lệ cho Conv và Residual Add. Bộ đọc từ chối `concat_shift=0` ở `Cin=96`, Conv shift 32 và Add shift 32. Đóng gói lại model đủ 23 RRDB cho đúng 16.821.328 byte, khớp từng byte với file triển khai. [Packer](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L76) · [Bộ đọc](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L244) · [Model triển khai](../kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin)
- **Địa chỉ bank.** `act_rd_b2` và `act_rd_b3` dùng trực tiếp trường `{1'b0, c_vec}`, tương đương trong mọi nhịp phát tap hợp lệ. Bản IP đóng gói có cùng logic. Hai đường vẫn đi vào các bank riêng. [Conv Engine](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L809)
- **Testbench.** Ca 2b tạo bản header tại vùng căn trang riêng và kiểm độ dài burst ngay trên lần bắt tay AR đầu. Ca 2d đặt shift 0 đúng trường của Conv `Cin=96`, còn ca 2e đặt Add shift 32 đúng header sau Conv thứ sáu. [Burst header](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L397) · [Concat và Add](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L467)
- **Biên dịch mô phỏng.** `xvlog` và `xelab` Vivado 2025.2 qua với cả 11 file RTL và testbench trên đĩa. Lượt rà chỉ cập nhật báo cáo Markdown. Chưa có kết quả synthesis, route hoặc thử board từ revision 3 hiện tại.
- **Hồi quy XSim.** Testbench trong repo chạy toàn bộ ca lỗi và job hợp lệ với `MODEL_BASE=0x1000`, burst 256 beat, local workspace 4 KiB và model huấn luyện 1 RRDB. Ca 2b dùng bản header trên trang riêng, xác nhận lượt đọc đầu 32 byte và biên 544 byte. Các ca 2d, 2e đều đạt. Job 5×3 khớp 180 byte RGB và 25 byte đệm stride, kết thúc sau 834.688 chu kỳ. Ca riêng sửa header lớp một nguồn tái hiện sai lệch đầu ra nêu trên. [Testbench](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L379)

## Kết quả xác minh IP revision 3 trước lần sửa miền shift

Đã đọc mục cập nhật của người sửa, rồi đối chiếu đủ 11 file trong [manifest RTL](../ip/realesrgan_x2plus/rtl/rtl_sources.f), gói IP Vivado, Block Design đã lưu, ABI, trình đóng gói model và testbench. Các bản sửa khai báo, giới hạn đọc model và MAC Array đã vào RTL. Block Design đang ở revision 2. Còn một trường hợp trình đóng gói chấp nhận shift bằng 0 cho phép toán đang bật và một khoảng trống trong ca kiểm tra burst khởi động.

### Xác minh từng mục đã sửa

| Mục | Kết quả độc lập |
|---|---|
| Khai báo `hdr_shift_bad` | **Đạt.** Khai báo ở dòng 63, trước hai chỗ dùng. `xvlog` và `xelab` Vivado 2025.2 qua với RTL hiện tại và testbench hệ thống. [Conv Engine](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L63) |
| Biên đọc model trước và sau header | **Đạt.** Với `READ_BURST_BEATS=256` và `MODEL_BASE=0x1000`, lượt AXI AR đầu mang `ARLEN=3`, tương ứng 4 beat hay 32 byte. Với model khai báo 544 byte, tất cả các burst được nhận nằm trong biên đó và IP trả `ERROR_CODE=3` khi bộ nạp Conv cần đọc tiếp. [Controller](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L602) · [DMA](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L322) |
| Shift lớn hơn 31 | **Đạt.** Testbench hệ thống xác nhận `conv_shift=32` trả mã 3. Ca bổ sung xác nhận `add_shift=32` trả mã 3 sau 6 Conv hoàn tất. Các hàm đóng gói từ chối 32 cho cả bốn trường shift. Xem trường hợp shift bằng 0 bên dưới. [Conv Engine](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L247) · [Residual Add](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L783) · [Packer](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L76) |
| MAC Array, tín hiệu dư và con trỏ RGB | **Đạt.** Còn một mẫu instance quad trong `generate`. Ba bit done còn lại dùng trong kiểm tra lockstep khi mô phỏng. RTL đã bỏ `fill_tile_*` và `eg_wait_lane`. Nhánh chung `eg_step_next` giữ điều kiện đợi phản hồi ghi khi flush. Testbench kiểm tra cả byte stride, byte canh và thời điểm IRQ. [MAC Array](../ip/realesrgan_x2plus/rtl/esrgan_mac_array.sv#L23) · [Controller](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L272) · [Testbench](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L468) |
| Tham số và workspace KV260 | **Đạt theo phạm vi đã ghi trong Markdown.** 18 ca Tcl với API thuộc tính mô phỏng xác nhận `PIXELS_PER_CYCLE=4`, burst 1–256, workspace bằng 0 hoặc bội 8, và tooltip KV260. Trần XGUI chung vẫn là 16 MiB. Mốc 1.835.008 byte tương ứng với 56 URAM còn lại nếu chỉ trừ 8 URAM activation của IP. Đây là giới hạn theo tài nguyên, còn mức đã thấy trong build cũ là cấu hình 1.310.720 byte sử dụng 40 URAM workspace. [XGUI](../Vivado/ip_repo_realesrgan_aes/realesrgan/xgui/axi_R_ESRGAN_ACCELERATOR_v1_0.tcl#L7) · [ABI](../ip/realesrgan_x2plus/ABI.md#L7) · [Utilization](../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_utilization_placed.rpt#L114) |
| IP đóng gói và Block Design | **IP repo đạt, build còn chờ.** Cả 11 file khớp RTL sau khi chuẩn hóa newline. Hai fileset synthesis và behavioral simulation có đủ file với đúng kiểu Verilog/SystemVerilog. `component.xml` là revision 3, còn BD là revision 2. `ipshared/7c80/src` còn 5 file cũ gồm Top, DMA, Controller, Conv Engine và MAC Array. Bitstream và routed checkpoint trong `impl_2` có ngày 07/12/2026. [Component XML](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml#L1716) · [Block Design](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1476) · [Nguồn synthesis đã dùng](../Vivado/project/project.runs/realesrgan_aes_soc_synth/runme.log#L40) |

### Các điểm còn sai hoặc dư

| Ưu tiên | Phát hiện | Cách xử lý |
|---|---|---|
| Cao trước khi build hoặc nạp board | **Block Design và output products chưa nhận revision 3.** Synthesis đã lưu sử dụng bản tạo dưới `ipshared`. | Nâng IP trong BD, sinh lại output products, rồi chạy synthesis và implementation trước khi lấy bitstream. |
| Vừa | **Packer chấp nhận `leaky_shift=0` và `concat_shift=0` ngay cả khi graph có Leaky ReLU hoặc Concat.** Gọi đúng hàm `_pack_conv` với hai trường hợp này cho thấy cả hai đều được ghi vào header. RTL dùng 0 để tắt nhánh. Khi Concat bị tắt, bộ nạp tiếp tục tăng địa chỉ theo nguồn đầu và bỏ các lần chuyển sang `cfg_src1..4`. Leaky ReLU bị tắt sẽ bỏ phép biến đổi theo dấu. Graph huấn luyện đang dùng có Leaky shift 28–30 và Concat shift 30. [Packer](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L76) · [Cờ bật trong Conv](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L257) · [Chuyển nguồn Concat](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L519) · [Ngõ ra Leaky ReLU](../ip/realesrgan_x2plus/rtl/esrgan_requant_unit.sv#L192) | Giữ miền 0–31 cho Conv và Residual Add. Với Leaky ReLU hoặc Concat hiện diện trong graph, yêu cầu 1–31. Cân nhắc chặn `concat_shift=0` ở RTL cho các lớp RDB có nhiều nguồn để bảo vệ cả các gói tạo ngoài packer. |
| Thấp | **Testbench trong repo chưa khóa chính xác burst đầu 32 byte.** Ca model ngắn chỉ kiểm biên 544 byte, còn địa chỉ mặc định `0xFA0` chỉ cách biên 4 KiB 96 byte. Riêng việc cắt burst theo trang có thể làm ca này qua dù cấu hình giới hạn header sai. [Địa chỉ mặc định](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L6) · [Ca 544 byte](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L384) | Bổ sung một cấu hình hồi quy ở địa chỉ căn trang, burst 256 và kiểm trực tiếp `ARLEN=3` trên lần đọc đầu. Lượt rà đã chạy kiểm tra này trong bản sao tạm của testbench. |
| Dọn mã | **Hai biểu thức địa chỉ bank cuối trong Conv có nhánh cộng luôn bằng 0 khi chạy bình thường.** `c_tap_x` là 2 bit và FSM chỉ chạy 0→1→2→0, nên `2'd2 < c_tap_x` và `2'd3 < c_tap_x` đều cho 0 ở các nhịp hợp lệ. [Địa chỉ bank](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L809) · [Bộ đếm tap](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L934) | Dùng trực tiếp trường `{1'b0, c_vec}` cho bank 2 và 3 nếu muốn rút gọn. Hai bank còn lại có điều kiện tăng địa chỉ thực sự. |

### Các `assign`, độ dài module và attribute synthesis

| Module | Dòng | Dòng bắt đầu bằng `assign` | Vai trò chính |
|---|---:|---:|---|
| Conv Engine | 1.250 | 83 | Nạp tham số và tile, điều phối hai slot, sinh địa chỉ bank, chạy MAC và requant, ghi kết quả. |
| Controller | 962 | 32 | Kiểm tra job, nạp header và LUT, xử lý RGB, tuần tự hóa mạng và báo lỗi/hoàn tất. |

Các phép `assign` chọn nguồn, tính địa chỉ, tạo mask và bắt tay mô tả logic tổ hợp. Chuyển chúng sang `always_comb` chủ yếu là đổi cách trình bày. Sau khi rà khai báo toàn bộ manifest, các chân `s_axi_awprot` và `s_axi_arprot` là trường hợp còn thấy khai báo nhưng CSR chưa giải mã. Chúng thuộc giao diện AXI đã đóng gói. [CSR](../ip/realesrgan_x2plus/rtl/esrgan_csr.sv#L30)

Các attribute `(* … *)` vẫn có vai trò cụ thể. `use_dsp` hướng tổng hợp dùng DSP hoặc logic fabric, `ram_style` chọn loại RAM, `cascade_height` điều khiển cách ghép UltraRAM, `max_fanout` hướng tối ưu tải tín hiệu, `dont_touch` giữ phần tử khỏi bị biến đổi và `X_INTERFACE_*` mô tả bus, clock, reset và ngắt để Vivado ghép BD. Chưa có số liệu synthesis/route revision 3 để kết luận có thể bỏ attribute nào mà vẫn giữ tài nguyên và timing như mong muốn. [MAC Quad](../ip/realesrgan_x2plus/rtl/esrgan_mac_quad.sv#L27) · [DMA UltraRAM](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L206) · [Wrapper AXI](../ip/realesrgan_x2plus/rtl/axi_R_ESRGAN_ACCELERATOR.v#L9)

### Kết quả mô phỏng và đối chiếu model

Đã chạy XSim 2025.2 với cache 256 beat và workspace local 4 KiB có spill ra DDR. Bộ ca đầy đủ kiểm cả cấu hình sai, magic sai, model thiếu, Conv shift sai, lỗi AXI đọc/ghi, reset giữa job, khóa CSR khi bận, IRQ và kết quả đầu ra. Bản sao testbench kiểm thêm burst khởi động 32 byte và lỗi Residual Add.

| Fixture | Kết quả | Byte RGB khớp | Byte đệm stride khớp | Chu kỳ job thành công |
|---|---|---:|---:|---:|
| 5×3, weight bằng 0, testbench gốc, bộ ca đầy đủ | PASS | 180 | 25 | 834.842 |
| 5×3, trọng số huấn luyện, bộ ca đầy đủ có thêm kiểm tra burst đầu và Residual Add | PASS | 180 | 25 | 834.688 |
| 5×15, trọng số huấn luyện, job hợp lệ qua biên tile dọc | PASS | 900 | 145 | 1.522.595 |

Các hàm đóng gói của dự án chạy bằng Python và NumPy cho ra model huấn luyện đủ 23 RRDB trùng từng byte với `x2plus_v4.bin` (16.821.328 byte). Hai fixture dùng trọng số huấn luyện có gói 1 RRDB (893.328 byte), khớp từng byte với đầu ra packer. RGB kỳ vọng được tính độc lập bằng NumPy từ graph và trọng số xuất gốc. [Packer](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L116) · [Model đóng gói](../kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin)

Tham chiếu NumPy chạy đủ 23 RRDB và khớp 102.144/102.144 byte RGB của vector chuẩn. Lần tạo fixture ban đầu lấy nhầm đầu ra sau RDB thứ nhất, khiến hai ca trọng số huấn luyện báo lệch. Khi tạo lại fixture, graph tham chiếu dùng đủ ba RDB và phép cộng residual của RRDB rồi mới sang Conv Body. [Vector chuẩn](../simulation/int8-reference/vector_01.npz)

Chưa chạy synthesis, place and route, tạo bitstream hoặc thử board với revision 3. Mô phỏng RTL dùng 1 RRDB. Ca RTL với đủ 23 RRDB cần tăng dung lượng mô hình DDR trong testbench từ 6 MiB để chứa model 16.821.328 byte và dời workspace ra sau vùng model. Lượt rà này cập nhật báo cáo Markdown. [Bản đồ DDR của testbench](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L6)

## Cập nhật trạng thái sửa lỗi (08/12/2026)

| Hạng mục | Trạng thái | Chi tiết đã cập nhật |
|---|---|---|
| Lỗi `xvlog` `VRFC 10-3380` (`hdr_shift_bad`) | **Đã sửa** | Chuyển khai báo `logic hdr_shift_bad;` lên trước `abort_model` / `abort_op` ở cả nguồn RTL và IP đóng gói ([esrgan_conv_engine.sv](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L63), [IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/esrgan_conv_engine.sv#L63)). |
| Prefetch header ban đầu dùng giới hạn CSR | **Đã sửa** | Khởi tạo `model_limit <= model_base + 32'd32` trong `ST_CFG4`, chỉ mở tới `model_base + total_model_bytes` tại `ST_HDR_WAIT` ([esrgan_ctrl.sv](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L602), [IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/esrgan_ctrl.sv#L602)). Đã thêm assertion `check_model_ar_limit` trong [tb_esrgan_hw.sv](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L106) và cập nhật [ABI.md](../ip/realesrgan_x2plus/ABI.md#L25). |
| Rút gọn `esrgan_mac_array` + kiểm tra đồng bộ | **Đã sửa** | Gom về 1 instance `u_quad` trong vòng `gen_quad` dùng `quad_done_vec`, giữ `mac_done = quad_done_vec[0]` và thêm assertion `ifndef SYNTHESIS` kiểm tra lockstep ở cả hai bản ([esrgan_mac_array.sv](../ip/realesrgan_x2plus/rtl/esrgan_mac_array.sv#L36), [IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/esrgan_mac_array.sv#L36)). |
| Trần `LOCAL_WORKSPACE_BYTES` phụ thuộc part | **Đã sửa** | Thêm tooltip và chú thích giới hạn URAM theo chip đích (KV260 tối đa 56 URAM = `1.835.008` B, khuyến nghị 40 URAM = `1.310.720` B) trong [XGUI](../Vivado/ip_repo_realesrgan_aes/realesrgan/xgui/axi_R_ESRGAN_ACCELERATOR_v1_0.tcl#L7) và [ABI.md](../ip/realesrgan_x2plus/ABI.md#L7). |
| Các phát hiện F1–F4 & dọn mã nguồn lượt trước | **Đã sửa** | Thêm `model_oob` / `rsp_oob` / `ERR_MODEL = 3` ([esrgan_dma_mem.sv](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L157)); khóa `PIXELS_PER_CYCLE = 4` và kiểm tra tham số DMA trong RTL/XGUI/[component.xml](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml#L1674); kiểm tra shift `0..31` trong RTL, [pack_x2plus_hw.py](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L80), [run_board.py](../ip/realesrgan_x2plus/run_board.py#L21), [tb_esrgan_hw.sv](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L384); xóa 5 dây `fill_tile_*`, alias `eg_wait_lane` và gộp `eg_step_next`. |
| Khai báo dư & biểu thức bank Conv + đồng bộ IP repo | **Đã sửa** | Rút gọn `act_rd_b2` và `act_rd_b3` thành `{comp_slot, c_ig, c_read_ly, 1'b0, c_vec}` do `(2'd2 < c_tap_x)` và `(2'd3 < c_tap_x)` luôn bằng `0` với `c_tap_x ∈ {0,1,2}` ([esrgan_conv_engine.sv](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L812), [IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/esrgan_conv_engine.sv#L812)); bổ sung newline cuối file cho [esrgan_mac_array.sv](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/esrgan_mac_array.sv#L60) để khớp từng byte với bản RTL gốc. |
| Chặn `leaky_shift=0` / `concat_shift=0` khi bật phép toán & lớp RDB | **Đã sửa** | Packer `_pack_conv` yêu cầu `1..31` khi `leaky_op` hoặc `concat_op` khác `None`; `HardwareModel._read_conv`/`_read_add` kiểm tra miền `0..31` và chặn `concat_shift=0` khi `cin > 64` ([pack_x2plus_hw.py](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L76), [pack_x2plus_hw.py#L244](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L244)). RTL `hdr_shift_bad` chặn `concat_shift=0` khi `cfg_cin > 64` và trả `ERROR_CODE=3` ([esrgan_conv_engine.sv](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L247), [IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/esrgan_conv_engine.sv#L247), [ABI.md](../ip/realesrgan_x2plus/ABI.md#L32)). |
| Testbench khóa burst header 32B & ca lỗi mới | **Đã sửa** | Cập nhật Test 2b trong [tb_esrgan_hw.sv](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L397) chạy ở địa chỉ căn trang 4 KiB (`MODEL_BYTES=4096`) và kiểm trực tiếp `ARLEN+1 == min(READ_BURST_BEATS, 4)` (4 beat = 32B); bổ sung Test 2d (`concat_shift=0` lớp RDB `Cin=96`, line 478) và Test 2e (`add_shift=32`, line 491) cùng trả `ERROR_CODE=3`, cập nhật lệnh mẫu trong [ABI.md](../ip/realesrgan_x2plus/ABI.md#L74). |
| Kiểm tra 2 chiều `concat_shift` (`Cin <= 64` / `Cin > 64`) & chuẩn hóa newline IP repo | **Đã sửa** | Cập nhật `hdr_shift_bad` thành `((cfg_cin > 8'd64) != (mem_rsp_rdata[23:16] != 8'd0))` để bắt cả trường hợp lớp 1 nguồn (`Cin <= 64`) có `concat_shift != 0` và lớp nhiều nguồn (`Cin > 64`) có `concat_shift == 0` ([esrgan_conv_engine.sv](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L247), [IP repo](../Vivado/ip_repo_realesrgan_aes/realesrgan/src/esrgan_conv_engine.sv#L247)); bổ sung kiểm tra `cin <= 64 and concat_shift != 0` trong `HardwareModel._read_conv` ([pack_x2plus_hw.py](../ip/realesrgan_x2plus/pack_x2plus_hw.py#L244)); thêm Test 2c2 kiểm tra `conv_first` (`Cin=12`) có `concat_shift=1` trả `ERROR_CODE=3`, `LAYER_INDEX=0` ([tb_esrgan_hw.sv](../ip/realesrgan_x2plus/tb/tb_esrgan_hw.sv#L467)); cập nhật [ABI.md](../ip/realesrgan_x2plus/ABI.md#L32) và bổ sung newline cuối file cho 4 file IP repo (`esrgan_top.sv`, `esrgan_dma_mem.sv`, `esrgan_ctrl.sv`, `esrgan_conv_engine.sv`) để đạt đồng nhất SHA-256 11/11 file. |
| Đồng bộ output Block Design & build bitstream mới | **Chờ chạy trong Vivado** | Hồi quy XSim (gồm Test 2c2 `concat_shift=1` tại `conv_first`, Test 2d `concat_shift=0` tại `Cin=96`, Test 2e `add_shift=32`, burst đầu 32B, 5×3 trọng số huấn luyện khớp 180B RGB + 25B stride) và đồng nhất SHA-256 **11/11 file** giữa RTL nguồn và IP repo (`coreRevision = 3`, [component.xml](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml#L1716)) **đã đạt**. Đã tạo sẵn script [upgrade_and_build_rev3.tcl](../Vivado/upgrade_and_build_rev3.tcl) để tự động nâng IP trong BD (`rev 2 → rev 3`), tạo lại output products (`project.gen/.../ipshared`), và chạy lại synthesis (`realesrgan_aes_soc_synth`) + implementation (`impl_2`) + bitstream mới. |

## Kết quả kiểm tra trước khi đóng gói revision 3

Đã rà lại đủ 11 file RTL, testbench hệ thống, ABI và XGUI. Có **một lỗi chặn biên dịch mô phỏng**, một vấn đề đồng bộ bản build và một trường hợp prefetch còn lệch với cam kết trong ABI.

### Các điểm còn lại

| Ưu tiên | Phát hiện | Hướng xử lý |
|---|---|---|
| Cao | **Vivado 2025.2 `xvlog` báo `VRFC 10-3380`.** Hai phép gán `abort_model` và `abort_op` dùng `hdr_shift_bad` ở dòng 125–126, còn khai báo nằm ở dòng 226. Lỗi có ở nguồn RTL và ở bản IP đóng gói. | Chuyển khai báo `hdr_shift_bad` lên cạnh `abort_model`. Bản sao thử nghiệm chỉ chuyển khai báo này đã qua `xvlog` và `xelab`. [Chỗ dùng](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L125) · [Chỗ khai báo](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L226) |
| Cao trước khi nạp board | **Output đã sinh của Block Design vẫn chứa 5 file đời trước** gồm DMA, Conv Engine, Controller, MAC Array và Top. 11/11 file trong thư mục IP đóng gói trùng RTL hiện tại về nội dung, bỏ qua newline cuối file. Log synthesis của SoC cho thấy run đã lưu lấy Conv từ `ipshared/7c80/src`. | Sau khi sửa lỗi biên dịch, cập nhật IP trong project và tạo lại output products, rồi chạy synthesis/implementation để kết luận về bitstream mới. [Repo trong project](../Vivado/project/project.xpr#L51) · [Nguồn Conv mà run đã lưu dùng](../Vivado/project/project.runs/realesrgan_aes_soc_synth/runme.log#L46) |
| Vừa | **Prefetch đầu tiên vẫn dùng giới hạn CSR trước khi đọc được `total_model_bytes`.** Trong `ST_CFG4`, `model_limit` được đặt bằng cuối vùng cấp phát. Controller chỉ thu hẹp nó ở từ thứ hai của header. Với cấu hình burst lớn, prefetch của header có thể đọc qua giới hạn mà header khai báo dù vẫn trong vùng CSR đã kiểm tra. Đây là khoảng hở so với ABI công bố biên cứng theo header. | Giới hạn lần đọc khởi động trong 32 byte header. Sau khi kiểm tra độ dài thì mở giới hạn đến cuối gói đã khai báo. Kiểm tra biên AXI AR trong mô phỏng thay vì chỉ dựa vào mã lỗi cuối job. [Khởi tạo giới hạn](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L602) · [Thu hẹp giới hạn](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L622) · [ABI](../ip/realesrgan_x2plus/ABI.md#L25) |
| Thấp | **XGUI cho khai báo workspace tới 16 MiB dù KV260 không có đủ UltraRAM.** Đây là trần số học của tham số. Báo cáo build KV260 ghi tổng 64 URAM, trong đó cấu hình hiện hành đã dùng 48. | Ghi rõ tham số phụ thuộc tài nguyên part, hoặc đặt giới hạn riêng cho IP dùng trên KV260. Cấu hình 1.310.720 byte hiện tại không bị vấn đề này. [XGUI](../Vivado/ip_repo_realesrgan_aes/realesrgan/xgui/axi_R_ESRGAN_ACCELERATOR_v1_0.tcl#L17) · [Utilization KV260](../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_utilization_placed.rpt#L114) |

### Các điểm đã sửa và chỗ có thể dọn tiếp

- **F1 · Giới hạn đọc model sau header.** DMA chặn yêu cầu model khi không còn đủ một từ 8 byte trước cả cache và phát AXI AR, rồi báo `rsp_error` cùng `rsp_oob`. Hai luồng Controller và Conv đều truyền lỗi này về mã 3. Đường RGB và workspace giữ quy tắc riêng. [DMA](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L322) · [Controller](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L504)
- **F2–F3 · Tham số IP.** RTL và XGUI đã khóa `PIXELS_PER_CYCLE = 4`, chặn dung lượng âm/lệch bội 8 và burst ngoài miền 1–256. Hàm kiểm tra XGUI qua 11 ca Tcl với API thuộc tính mô phỏng, gồm giá trị mặc định, giá trị biên và giá trị sai. [Top](../ip/realesrgan_x2plus/rtl/esrgan_top.sv#L73) · [DMA](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L74)
- **F4 · Shift.** ABI đã ghi miền 0–31. Hai đường kiểm tra trường shift của Conv và Residual Add đã có trong RTL với mã lỗi 3. Phần Conv còn vướng thứ tự khai báo ở trên. [Conv](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L247) · [Residual Add](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L783)
- **Khai báo dư.** Năm `fill_tile_*` và alias `eg_wait_lane` đã được xóa. Phần tăng con trỏ RGB đã dùng chung một nhánh `eg_step_next` và vẫn đợi phản hồi ghi ở các beat cần flush. [Controller](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L270)
- **Chỗ dọn tiếp trong MAC Array.** Hai nhánh `gen_q0` và `gen_qn` lặp gần nguyên danh sách port, chỉ khác chân `quad_done`. Có thể dùng một instance trong vòng `generate` và lấy bit 0 của vector done. Các bit không có nơi đọc có thể được tối ưu. Đây là vấn đề độ dài RTL và tên phân cấp khi debug. [MAC Array](../ip/realesrgan_x2plus/rtl/esrgan_mac_array.sv#L32)

### Kết quả kiểm chứng của lượt này

- `xvlog` trên RTL nguyên bản xác nhận lỗi ở `hdr_shift_bad`. Chỉ bản sao tạm di chuyển khai báo đã qua cả phân tích và elaboration với testbench toàn IP.
- **PASS DMA** trên RTL gốc với burst hợp lệ 256 beat, đọc từ cuối cache mà không phát thêm AR, và cắt prefetch còn một beat ở biên 4 KiB.
- **PASS XSim toàn IP.** Bản sao tạm chạy `tb_esrgan_hw` ở chế độ job hợp lệ, cache burst 64 beat, local workspace 4 KiB có spill sang DDR. Các fixture tổng hợp dùng weight bằng 0 và RGB khác nhau theo kênh. Lượt này chưa đối chiếu dữ liệu từ model huấn luyện.

  | ROI vào | Byte RGB khớp | Byte đệm stride khớp | Chu kỳ |
  |---|---:|---:|---:|
  | 5×3 | 180 | 25 | 838.023 |
  | 5×15 | 900 | 145 | 1.526.031 |
  | 65×3 | 2.340 | 25 | 2.861.933 |

  Ca 5×15 vượt chiều cao tile 6 hàng ở miền LR. Ca 65×3 vượt chiều rộng tile 32 cột ở miền LR. Cả ba ca kết thúc với trạng thái DONE và kiểm tra được byte canh quanh buffer xuất.

- Chưa có synthesis, place and route hay bitstream mới trong lượt rà. RTL nguồn và các bản artefact Vivado của dự án được giữ nguyên.

## Báo cáo của lượt kiểm tra trước

## Kết luận

- **Ưu tiên sửa giới hạn đọc model.** RTL hiện dùng giới hạn gói để tính chiều dài prefetch, nhưng DMA vẫn có thể phát một beat khi yêu cầu đọc tham số đã nằm ngoài vùng hợp lệ.
- **Siết các tham số cấu hình trong Vivado.** `PIXELS_PER_CYCLE` xuất hiện trong giao diện IP nhưng không điều khiển datapath. Hai tham số dung lượng workspace và chiều dài burst có tác dụng thật nhưng chưa có kiểm tra miền giá trị.
- **Có thể xóa 5 tín hiệu nội bộ không có nơi đọc.** Các bản sao thanh ghi ở datapath DSP cần đánh giá riêng theo kết quả tổng hợp và timing.

## Phạm vi

Rà đủ 11 file trong [danh sách nguồn RTL](../ip/realesrgan_x2plus/rtl/rtl_sources.f), bắt đầu từ `axi_R_ESRGAN_ACCELERATOR` đến các module con. Cả 11 file khớp SHA-256 giữa thư mục RTL, [IP đã đóng gói](../Vivado/ip_repo_realesrgan_aes/realesrgan/component.xml) và bản `ipshared/7c80/src` của Block Design `realesrgan_aes_soc`. Các bản `x2plus_*.sv`, `perf_*.sv` và `job_check.sv` ở thư mục cha nằm ngoài danh sách tích hợp này. Báo cáo chỉ rà soát, RTL chưa được chỉnh sửa.

## Các lỗi và thiếu sót cần xử lý

### F1. Yêu cầu đọc model thiếu chặn biên cứng · Ưu tiên cao

**Bằng chứng.** Controller tính `model_limit = model_base + model_bytes` từ CSR. Header v4 có `total_model_bytes` riêng nhưng RTL chỉ kiểm tra giá trị nằm trong khoảng từ 544 đến `model_bytes`. Sau khi kiểm tra header, bộ nạp Conv và Residual Add tiếp tục tăng con trỏ theo mỗi từ 8 byte. DMA dùng `q_limit` để tính số beat còn lại, nhưng nếu kết quả bằng 0 thì `clamped_beats` trở thành 1 và đường cache miss vẫn có thể phát AXI AR. Giới hạn chiều dài prefetch vì vậy chưa bảo đảm chính yêu cầu đọc nằm trong gói. [Controller, kiểm tra header](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L240) · [Controller, xác lập giới hạn](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L597) · [Conv, bộ nạp](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L322) · [DMA, tính burst](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L142) · [DMA, phát AR](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L290)

**Ảnh hưởng.** Với gói thiếu dữ liệu hoặc khai báo độ dài không nhất quán, RTL có thể đọc dữ liệu ngoài gói. Nếu AXI trả `OKAY`, dữ liệu đó có thể được hiểu thành tham số và làm sai kết quả mà không báo lỗi.

**Hướng sửa.** Chốt biên gói theo header đã kiểm tra trong vùng CSR. Kiểm tra yêu cầu đọc model bao đủ một từ 8 byte trong biên trước khi tra cache hoặc phát AR. Quy định mã lỗi cho gói thiếu dữ liệu và trả về CSR/IRQ. Tách quy tắc này khỏi đọc RGB888 vì DMA hiện đọc từ 64 bit căn lề để lấy các byte RGB, kể cả ở cuối dòng lẻ. Cơ chế này được xác nhận qua đọc RTL.

### F2. IP cho cấu hình số pixel mỗi nhịp nhưng datapath cố định · Ưu tiên vừa

`PIXELS_PER_CYCLE` được công khai trong XGUI và đi từ wrapper xuống `esrgan_top`, nơi nó chỉ được khai báo. Conv, MAC, requant và đường ghi tile dùng bốn pixel cố định. Đổi tham số trên Block Design sẽ không đổi số lane hay throughput. Giữ cổng tương thích và chỉ chấp nhận `4`, hoặc bỏ tham số công khai khi nâng phiên bản IP. [XGUI](../Vivado/ip_repo_realesrgan_aes/realesrgan/xgui/axi_R_ESRGAN_ACCELERATOR_v1_0.tcl#L5) · [Wrapper](../ip/realesrgan_x2plus/rtl/axi_R_ESRGAN_ACCELERATOR.v#L124) · [Top](../ip/realesrgan_x2plus/rtl/esrgan_top.sv#L3) · [Conv, vòng generate pixel](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L814)

### F3. Hai tham số DMA cho phép giá trị ngoài miền hỗ trợ · Ưu tiên vừa

| Tham số | Bằng chứng và ảnh hưởng | Miền nên khai báo |
|---|---|---|
| `LOCAL_WORKSPACE_BYTES` | Số từ URAM lấy phần nguyên của dung lượng chia 8, còn `local_hit` so với dung lượng gốc. Ví dụ cấu hình 9 byte chỉ tạo một từ 64 bit nhưng offset 8 vẫn được phân loại là local, trỏ đến từ thứ hai không tồn tại. | `0` để tắt hoặc bội số dương của 8 trong dung lượng mà thiết kế hỗ trợ. |
| `READ_BURST_BEATS` | Dùng trực tiếp làm độ sâu cache và chiều dài prefetch, còn `ARLEN` chỉ mã hóa tối đa 256 beat theo AXI4. Giá trị ngoài miền có thể làm số beat trên bus khác số beat DMA ghi nhận. | Số nguyên từ 1 đến 256. |

Giá trị hiện hành `1310720` và `64` phù hợp với hai miền trên. Các hàm `validate_PARAM_VALUE` trong XGUI hiện trả `true` vô điều kiện. Kiểm tra ở IP Packager và ở điểm tham số hóa RTL nếu module còn được tích hợp trực tiếp. [Khai báo kích thước DMA](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L66) · [Decode workspace](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L129) · [XGUI](../Vivado/ip_repo_realesrgan_aes/realesrgan/xgui/axi_R_ESRGAN_ACCELERATOR_v1_0.tcl#L17) · [Arm AMBA AXI, chiều dài burst](https://support.arm.com/documentation/102202/0300/Channel-signals)

### F4. ABI chưa nói rõ miền của các trường shift · Ưu tiên thấp

ABI mô tả shift theo trường byte hoặc từ 64 bit. RTL chỉ chốt 5 bit cho `conv_shift`, `leaky_shift`, `concat_shift` và `add_shift`. Cờ bật Leaky ReLU và concat lại so sánh cả byte với 0. Giá trị ngoài miền 0–31 vì vậy có thể bị cắt bit âm thầm. Các shift trong graph tham chiếu hiện nằm trong 28–30 nên phát hiện này không chứng minh sai số ở model đang dùng. Ghi rõ miền trong ABI và kiểm tra giá trị trước khi dùng. [Định dạng ABI](../ip/realesrgan_x2plus/ABI.md#định-dạng-gói-tham-số-tuần-tự-abi-v4-căn-lề-8-byte) · [Conv, giải mã shift](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L254) · [Controller, giải mã add shift](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L769)

## Khai báo dư và phần code có thể rút gọn

| Vị trí | Phát hiện | Xử lý |
|---|---|---|
| [Conv Engine](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L97) | `fill_tile_x/y/w/h/yoff` chỉ xuất hiện ở khai báo và 5 phép gán. Loader dùng `fill_cur_*`. | Xóa 5 tín hiệu và 5 phép gán. Giữ các descriptor `act_tile_*` vì scheduler đọc qua `comp_tile_*`. |
| [Controller](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L255) | `eg_wait_lane` là alias cùng độ rộng của `eg_hit_lane` và có một nơi dùng. | Có thể dùng trực tiếp `eg_hit_lane`. Đây là dọn mã nguồn. |
| [MAC Array](../ip/realesrgan_x2plus/rtl/esrgan_mac_array.sv#L23) | `quad_done_vec[3:1]` được nối nhưng chỉ bit 0 được đọc. Bốn quad nhận chung clock, reset, issue và last. | Có thể nối dùng riêng cờ của quad 0. Nếu muốn dùng cả bốn cờ để kiểm chứng đồng bộ, thêm assertion trong mô phỏng. |
| [CSR](../ip/realesrgan_x2plus/rtl/esrgan_csr.sv#L29) | `s_axi_awprot`, `s_axi_arprot` được khai báo nhưng CSR không dùng để phân quyền truy cập. | Giữ chân giao diện AXI như đang đóng gói. Chỉ cần logic giải mã nếu hệ thống có yêu cầu áp dụng thuộc tính bảo vệ đến CSR. |
| [SIMD](../ip/realesrgan_x2plus/rtl/esrgan_simd_unit.sv#L119), [Conv concat](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L549), [Requant](../ip/realesrgan_x2plus/rtl/esrgan_requant_unit.sv#L104) | Có bản sao giá trị cho các nhánh tích riêng. Log tổng hợp có `Synth 8-6014` cho các bản sao đã tối ưu. Với `rq_ll_m/p`, hai toán hạng phần thấp có 17 bit dữ liệu và một bit 0. Kết quả chỉ cần 34 bit và log có `Synth 8-3936` xác nhận cắt từ 36 xuống 34. | Có thể diễn đạt lại nếu cần dễ đọc, nhưng lợi ích phần cứng đã được công cụ thu một phần. Giữ số nhịp và kiểm tra DSP inference/timing nếu sửa. [Log tổng hợp](../Vivado/project/project.runs/realesrgan_aes_soc_synth/runme.log#L447) |

### Độ dài Conv Engine và Controller

| Module | Quy mô | Chỗ có thể gom mà vẫn giữ kiến trúc |
|---|---:|---|
| Conv Engine | 1.250 dòng, 86 `assign` | Bốn công thức `act_rd_b0..3` có cùng cấu trúc, phù hợp với `generate` nếu giữ đúng độ rộng. Có thể tách bộ nạp tham số và bộ ghi output với cùng giao thức ready/valid. Các FSM nạp tile, lịch MAC, ping-pong và các tầng RAM/MAC hiện phục vụ việc chạy chồng lấp. [Tính địa chỉ bank](../ip/realesrgan_x2plus/rtl/esrgan_conv_engine.sv#L809) |
| Controller | 959 dòng, 32 `assign` | Đoạn tăng con trỏ pixel/kênh RGB lặp giữa `ST_EGR_PACK` và `ST_EGR_WR_WAIT`. Có thể dùng chung phần cập nhật sau khi điều kiện tiến byte đã thỏa. Giữ thời điểm chờ ACK khi bộ đệm vừa phát lệnh ghi. Ingress, egress và sequencer có thể tách để đọc dễ hơn. [Egress FSM](../ip/realesrgan_x2plus/rtl/esrgan_ctrl.sv#L866) |

Các `assign` chọn slot, tạo mask, tính địa chỉ hoặc decode trạng thái biểu diễn logic thực. Đổi sang `always_comb` chủ yếu đổi cách trình bày. Giữ `use_dsp`, `ram_style`, `max_fanout`, `dont_touch`, `cascade_height` và metadata AXI trong lượt dọn mã. Chúng điều khiển ánh xạ FPGA hoặc tích hợp Block Design. [AMD UG901](https://docs.amd.com/r/2024.2-English/ug901-vivado-synthesis) · [AMD UG994](https://docs.amd.com/r/2024.1-English/ug994-vivado-ip-subsystems/List-of-Supported-X_-Attributes)

## Đối chiếu từng module

| Module | Phần đã rà | Kết quả |
|---|---|---|
| `axi_R_ESRGAN_ACCELERATOR` | Tham số và metadata AXI | F2, F3 qua cấu hình IP. |
| `esrgan_top` | Kết nối CSR, DMA, Controller, Conv và tín hiệu xóa cache theo job | F2. |
| `esrgan_csr` | Tách AW/W, `WSTRB`, khóa ghi khi busy, W1C và IRQ | Hai chân `AxPROT` hiện không được giải mã. |
| `esrgan_ctrl` | Hình học, kiểm tra vùng, header/LUT, sequencer, RGB | F1, F4, alias và cập nhật con trỏ lặp. |
| `esrgan_dma_mem` | Decode local/DDR, cache, burst, phản hồi lỗi | F1, F3. |
| `esrgan_conv_engine` | Nạp tham số/tile, điều phối slot, địa chỉ bank, ghi tile | F1, F4 và 5 tín hiệu dư. |
| `esrgan_conv_banks` | Cổng đọc/ghi, chọn lane, trễ đọc RAM | Chưa phát hiện lỗi hoặc khai báo dư riêng qua rà soát tĩnh. |
| `esrgan_mac_array` | Phân quad, chọn tổng từng lane và cờ hoàn tất | Ba bit `quad_done_vec` không có nơi đọc. |
| `esrgan_mac_quad` | Pipeline valid/last, tích INT8, cây cộng, accumulator | Có cảnh báo cắt `q_wgt_vec_reg` trong log, cạnh các bản tin gộp thanh ghi và DSP absorption. RTL phân phối toàn bộ vector. Không có đủ bằng chứng để coi cảnh báo là mất dữ liệu chức năng. [Log](../Vivado/project/project.runs/realesrgan_aes_soc_synth/runme.log#L1548) |
| `esrgan_requant_unit` | Ghép tích có dấu, làm tròn, bão hòa, đồng bộ lane/valid | Có bit cao dư đã được synthesis cắt. |
| `esrgan_simd_unit` | Residual Add và nearest ×2, chia beat khi ghi | Có bản sao toán hạng được synthesis gộp. |

## Kiểm chứng

- Đã đối chiếu SHA-256 cho 11 file ở cả ba vị trí và kiểm tra tham chiếu đến các tín hiệu nghi dư.
- Đã đọc log Vivado có sẵn của run `realesrgan_aes_soc_synth`. Báo cáo timing có sẵn của `impl_2` ghi WNS +0,300 ns và WHS +0,010 ns ở cấp SoC. Số liệu này thuộc build đã lưu. [Timing report](../Vivado/project/project.runs/impl_2/realesrgan_aes_soc_wrapper_timing_summary_routed.rpt#L144)
- **PASS mô phỏng đơn vị requantization.** Icarus `vvp` khớp 80 giao dịch liên tiếp, mỗi giao dịch gồm 4 kết quả INT8, cùng `out_lane` và `out_last`. Phép thử dùng đầu vào dương/âm, hệ số conv 5 với shift 3, và nhánh dương/âm Leaky ReLU có hệ số 4/1 với shift 2. Bộ biên dịch Icarus trên Windows trả mã access violation sau khi sinh file mô phỏng, nhưng `vvp` chạy file unit test đến `$finish` và trả mã 0.
- **Chưa có kết quả mô phỏng toàn IP trong lượt rà này.** Trình tạo fixture chuẩn thiếu NumPy trong Python mặc định. Với fixture tổng hợp 5×3, Icarus sinh file mô phỏng nhưng chưa trả PASS/FAIL trước khi dừng. Vivado `xvlog` cũng chưa khởi động thành công trong phiên này. Các phát hiện F1–F4 dựa trên RTL, metadata và dữ liệu tham chiếu. Chưa chạy synthesis, route hay đối chiếu bitstream mới.
