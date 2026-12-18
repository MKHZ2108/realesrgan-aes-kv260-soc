# Rà soát SoC Real-ESRGAN x2plus và AES trên KV260

Ngày 08/12/2026 · Vivado 2025.2 · `xck26-sfvc784-2LV-c`

Đã rà thiết kế đang chọn `realesrgan_aes_soc_wrapper`, gồm Zynq PS, AXI SmartConnect, hai khối reset, Real-ESRGAN và AES. Đã đối chiếu RTL, Block Design, HDL sinh ra, HWH và log synthesis hiện có. Ba lỗi giao thức tái hiện khi testbench điều khiển trực tiếp cổng AXI-Lite của AES. Khả năng gặp chúng trên đường PS → SmartConnect → AES với driver hiện tại chưa được đo. Đường dữ liệu AXI chính của cấu hình hiện tại khớp độ rộng ở hai đầu mỗi net. [Top dự án](../Vivado/project/project.xpr#L97)

## Lỗi logic đã tái hiện

| Mức ở cấp IP | Phát hiện | Bằng chứng và cách sửa |
|---|---|---|
| Cao | **AES mất giao dịch ghi khi `W` đi trước `AW`.** RTL đã bật `WREADY` nhưng FSM chỉ ghi nhận giao dịch khi có địa chỉ. Logic ghi register dùng `WVALID` và có thể chọn địa chỉ từ giao dịch trước. | Trong test, cả `W` và `AW` đều bắt tay. Register đích vẫn bằng 0 và số phản hồi `B` giữ nguyên ở 1 từ giao dịch đối chứng. Chốt địa chỉ riêng, chốt dữ liệu và `WSTRB` riêng, rồi chỉ commit khi cả hai đã bắt tay. [FSM ghi AES](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip_slave_lite_v1_0_S00_AXI.v#L173) · [Decode ghi](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip_slave_lite_v1_0_S00_AXI.v#L238) · Test · [Arm AXI, quan hệ AW/W](https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/IHI0022H_amba_axi_protocol_spec.pdf#page=44) |
| Cao | **AES mất phản hồi ghi khi bên nhận giữ `BREADY=0`.** Trong khi `BVALID` cũ đang chờ, FSM vẫn có thể nhận lần ghi tiếp theo nhưng chỉ có một bit `BVALID` để theo dõi phản hồi. | Test có 3 giao dịch ghi được nhận, gồm 1 đối chứng và 2 trong thời gian giữ `BREADY=0`. Chỉ có 2 phản hồi sau khi nhả `BREADY`. Dừng nhận giao dịch mới khi phản hồi cũ còn chờ, hoặc bổ sung hàng đợi có dung lượng phù hợp. [FSM ghi AES](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip_slave_lite_v1_0_S00_AXI.v#L182) · Test |
| Cao | **AES đổi `RDATA` trong khi một phản hồi đọc đang chờ.** FSM chốt `ARADDR` nhưng `RDATA` vẫn lấy trực tiếp từ mux thanh ghi và kết quả AES đang thay đổi. | Khi đọc `STATUS` ở `0xD4` và giữ `RREADY=0` qua lúc AES hoàn thành, `RDATA` đổi từ `0x00000000` thành `0x00000003` trong cùng một phản hồi `RVALID=1`. Chốt dữ liệu và mã phản hồi khi bắt tay `AR`, rồi giữ đến khi bắt tay `R`. [FSM đọc AES](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip_slave_lite_v1_0_S00_AXI.v#L310) · [Mux STATUS](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip_slave_lite_v1_0_S00_AXI.v#L470) · [Cách chốt RDATA ở CSR Real-ESRGAN](../ip/realesrgan_x2plus/rtl/esrgan_csr.sv#L207) |

### Khả năng xảy ra khi chạy driver trên KV260

Driver nạp từng word 32 bit qua MMIO, ghi START, sau đó poll STATUS và đọc kết quả. Driver không điều khiển trực tiếp thứ tự AW/W hay mức BREADY/RREADY ở chân AES. SmartConnect làm chuyển đổi AXI4 sang AXI4-Lite trên đường M01. Wrapper sinh ra có `C_SINGLE_ISSUING=0` và khai báo tối đa 8 outstanding mỗi chiều. Các tham số này cho biết cấu hình, còn thứ tự AW/W và thời điểm nhận phản hồi trên cổng AES cần được quan sát trong từng giao dịch. [Driver MMIO](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L226) · [Luồng chạy AES](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L476) · [Wrapper M01](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/ip/realesrgan_aes_soc_axi_smc_0/bd_0/ip/ip_40/synth/bd_35c1_m01e_0.sv#L270) · [AMD PG247, chuyển sang AXI4-Lite](https://docs.amd.com/r/en-US/pg247-smartconnect/Conversion-to-AXI4-Lite)

| Ca biên | Điều kiện để thấy lỗi trên đường đang dùng |
|---|---|
| W đến trước AW | M01 phải cho W bắt tay với AES trước AW của cùng lần ghi. Testbench làm được điều này trực tiếp. Chưa có trace cho thấy M01 của cấu hình này phát theo thứ tự đó. |
| BREADY thấp | M01 phải giữ BREADY thấp trong khi một phản hồi cũ đang chờ, đồng thời AES vẫn nhận được lần ghi kế tiếp. Việc driver gọi nhiều lần ghi liên tiếp chưa đủ để chứng minh hai điều kiện xảy ra cùng lúc. |
| RREADY thấp | M01 phải giữ phản hồi đọc đang chờ đúng lúc register được đọc thay đổi. Poll STATUS tạo ra các lần đọc gần thời điểm DONE. Ca test giữ RREADY thấp có chủ đích qua thời điểm đó. Chưa có trace cho thấy M01 giữ RREADY thấp trong cùng khoảng thời gian khi chạy driver. |

Trace ngay tại M01 khi chạy self-test TC16 của driver sẽ cho biết có gặp các điều kiện trên trong lần đo. Kết quả self-test cho biết dữ liệu đầu ra có khớp trong lượt chạy đó.

## Độ rộng cổng và bản đồ địa chỉ

Đã kiểm tra 318 kết nối cổng ở 6 instance trên HDL sinh ra, đối chiếu HWH và khai báo cổng trong các wrapper HDL có sẵn. 151 net top có đúng một nguồn lái và có đích nhận, kể cả các net đi qua phép lấy bit. Bảng ghi `DATA/ADDR` theo bit. [HDL top và khai báo net](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/synth/realesrgan_aes_soc.v#L17) · [Các nhóm AXI của BD](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1548)

| Đường | Giao thức | DATA/ADDR | Clock |
|---|---|---:|---:|
| PS HPM0 → SmartConnect S00 | AXI4 | 128/40 | 100 MHz |
| SmartConnect M00 → CSR Real-ESRGAN | AXI4-Lite | 32/8 | 200 MHz |
| SmartConnect M01 → AES | AXI4-Lite | 32/16 | 100 MHz |
| DMA Real-ESRGAN → SmartConnect S01 | AXI4 | 64/32 | 200 MHz |
| SmartConnect M02 → PS HPC0/DDR | AXI4 | 128/49 | 200 MHz |

- Đường DMA 64 bit đi vào SmartConnect. Phía DDR xuất từ cổng khác của SmartConnect ở 128 bit. Ở nhánh DDR, HDL sinh ra lấy bit `[0]` của `ARUSER/AWUSER` 16 bit để nối chân 1 bit trên PS và buộc `ARID/AWID` 6 bit của PS về 0. Đây là các đường sideband. DMA Real-ESRGAN không phát `AxUSER` hay `AxID`, và địa chỉ DDR trên SmartConnect chỉ mở cho DMA này. [Kết nối tại HPC0](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/synth/realesrgan_aes_soc.v#L458) · [Địa chỉ DMA](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1669)
- Đường AES ghép tám word 32 bit thành key 256 bit, ba word thành nonce 96 bit, bốn khối 128 bit thành dữ liệu 512 bit, và năm word thành AAD 160 bit. Test vector đi kèm driver khớp đủ 512 bit ciphertext và 128 bit tag qua các thanh ghi AXI. [Cách ghép từ thanh ghi](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip_slave_lite_v1_0_S00_AXI.v#L371) · [Vector của driver](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L82)
- PS thấy CSR Real-ESRGAN tại `0xA0000000` trong cửa sổ 4 KiB và AES tại `0xA0010000` trong cửa sổ 64 KiB. DMA thấy DDR_LOW từ `0x00000000` đến `0x7FFFFFFF`. Các vùng được cấp trong từng address space không chồng lấn. [Address Editor đã lưu](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1626)
- **Cửa sổ AES rộng hơn phần địa chỉ được giải mã.** Cổng mang 16 bit địa chỉ nhưng RTL đọc/ghi bằng `[7:2]`, nên bank 256 byte lặp trong 64 KiB. Test xác nhận ghi và đọc `0x0104` tác động cùng register với `0x0004`. Các offset chuẩn của driver nằm trong bank đầu. Có thể kiểm tra các bit cao khi giải mã để báo lỗi cho offset ngoài bank. [Hằng số giải mã](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip_slave_lite_v1_0_S00_AXI.v#L69) · [Cấu hình cửa sổ AES](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1636)
- **Tham số cổng AES đang mở rộng hơn RTL hỗ trợ.** `C_S00_AXI_DATA_WIDTH` và `C_S00_AXI_ADDR_WIDTH` xuất hiện trong XGUI. Gọi trực tiếp hai hàm validate cho thấy chúng chấp nhận data width 64 và address width 4. Register, phần xử lý `WSTRB` và các phép ghép khối AES thiết kế theo word 32 bit, còn AXI metadata ghi 32/16. Cấu hình SoC hiện dùng đúng 32/16. Nên khóa hai tham số theo cấu hình hỗ trợ hoặc sửa toàn bộ decode và metadata khi cần tham số hóa. [XGUI AES](../Vivado/ip_repo_realesrgan_aes/aes/xgui/aes_final_ip_v1_0.tcl#L16) · [Metadata wrapper](../Vivado/ip_repo_realesrgan_aes/aes/src/aes_final_ip.v#L21)
- Log Vivado ở lượt rà trước ghi 6 cảnh báo rộng 5/8 bit trên `EMIOSDIO0/1` trong wrapper PS8 của AMD. XCI của BD tắt cả SD0 lẫn SD1 và các chân EMIO đó nằm ngoài 5 đường AXI đã kiểm tra. [Wrapper PS8](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/ip/realesrgan_aes_soc_zynq_ultra_ps_e_0_0/hdl/zynq_ultra_ps_e_v3_5_8.v#L4659) · [Cấu hình SD](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/ip/realesrgan_aes_soc_zynq_ultra_ps_e_0_0/realesrgan_aes_soc_zynq_ultra_ps_e_0_0.xci#L305)

## Clock, reset, IRQ và khả năng dựng lại

- BD có hai miền khoảng 100 và 200 MHz. SmartConnect nối cả `aclk` và `aclk1`. Hai khối reset đồng bộ theo từng clock và cùng nhận `pl_resetn0` active-low. SmartConnect có một chân reset và tự đồng bộ sang các miền đã nối. IRQ của Real-ESRGAN nối tới `pl_ps_irq0`; HWH khai báo level-high và BD bật IRQ0. [Nets BD](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1580) · [HWH](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/hw_handoff/realesrgan_aes_soc.hwh#L29) · [AMD PG247, clock](https://docs.amd.com/r/en-US/pg247-smartconnect/Clocking) · [AMD PG247, reset](https://docs.amd.com/r/en-US/pg247-smartconnect/Resets)
- **Script tạo BD từ đầu vẫn mô tả sơ đồ một clock.** Script nối accelerator và HPC0 vào `pl_clk0`, tạo một khối `rst` và không tạo đường `axi_smc/aclk1`. Sơ đồ đang lưu dùng `pl_clk1` cùng `rst_200M` cho Real-ESRGAN. Khi dựng lại từ đầu bằng script, cần đồng bộ cấu hình clock/reset với BD đang dùng. [Script](../scripts/create_realesrgan_aes_soc.tcl#L69) · [BD hiện tại](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1603)
- Block Design đã dùng Real-ESRGAN revision 3. Cả 11 file Real-ESRGAN và 10 file AES trong output products khớp từng byte với IP repo. Log synthesis ở lượt rà trước đọc Real-ESRGAN từ `ipshared/b9d1` và AES từ `ipshared/3144`. Lượt rà chưa có bằng chứng timing routed cho phương án DMA 128 bit. File `system.bit` trong gói triển khai vẫn mang ngày 07/12/2026. [Revision BD](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1476) · Nguồn sinh Real-ESRGAN · [Nguồn sinh AES](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/ipshared/3144/src/aes_final_ip.v#L9) · [Bitstream triển khai](../kv260_sd_deploy/sd_card_root/system.bit)

## Ảnh hưởng toàn SoC nếu nâng DMA Real-ESRGAN lên 128 bit

### Tài nguyên chia sẻ

- **SmartConnect và DDR.** CPU qua HPM0/S00 đi tới hai slave điều khiển M00/M01. DMA của Real-ESRGAN qua S01/M02 đi tới HPC0/DDR_LOW. Address Editor loại DDR trên đường HPM0 và loại hai slave điều khiển khỏi address space của DMA. Do đó burst DMA không nhắm vào AES hay CSR. Các luồng vẫn dùng cùng SmartConnect ở PL, còn traffic DDR của DMA hội tụ với CPU và các ngoại vi PS tại hệ thống nhớ DDR của PS. [Đường AXI trong BD](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1548) · [Các ánh xạ và loại trừ](../Vivado/project/project.srcs/realesrgan_aes_soc/bd/realesrgan_aes_soc/realesrgan_aes_soc.bd#L1626) · [AMD UG1085, bộ điều khiển DDR](https://docs.amd.com/r/en-US/ug1085-zynq-ultrascale-trm/System-Block-Diagram)
- **CPU, SD và Ethernet.** CPU đọc/ghi buffer trong DDR, poll `STATUS` và `LAYER_INDEX` trong khi job đang chạy. SD1 và GEM3 được bật trong Device Tree. Khi Linux hoặc các ngoại vi này cần truy cập RAM cùng lúc, lưu lượng DMA có thể làm tăng độ trễ và dao động độ trễ của các truy cập đó. Pool `no-map` 64 MiB dành địa chỉ chứa model, workspace và ảnh, còn băng thông của DDR vẫn dùng chung. [Driver inference](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L349) · [Pool DDR](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi#L28) · [SD và Ethernet](../kv260_sd_deploy/petalinux_kieu1/system-user.dtsi#L71)
- **AES.** AES chỉ có slave AXI-Lite. CPU đưa từng khối 64 byte vào register và đọc kết quả, tag qua MMIO. Khối AES dùng clock riêng khoảng 100 MHz. Demo giữ cùng một lock quanh inference và phần mã hóa ảnh, gọi AES sau khi inference trả kết quả. Vì vậy một request demo hiện không chủ động chạy hai IP đồng thời. Nếu chạy đồng thời từ hai luồng riêng, cần đo thời gian MMIO và thời gian pha AES, bên cạnh thời gian tính của lõi. [Luồng demo](../kv260_sd_deploy/sd_card_root/demo/kv260_demo.py#L370) · [Driver AES](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L570) · [Clock AES](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/hw_handoff/realesrgan_aes_soc.hwh#L453)
- **Ưu tiên và giới hạn hiện có.** RTL gán `ARQOS=0`, `AWQOS=0`, ghi từng beat và chỉ nhận yêu cầu mới ở `S_IDLE`. Đọc DDR chờ hết burst, ghi chờ phản hồi B. HWH ghi `PSU__DDR_QOS_ENABLE=0` và mã khởi tạo PS ghi QoS đọc/ghi AFIFM0 bằng 0. Cấu hình hiện tại theo kiểu best effort, không có mức băng thông dành riêng đã xác nhận cho Real-ESRGAN. Đổi bit QoS ở RTL cần xét cả override ở PS. [DMA](../ip/realesrgan_x2plus/rtl/esrgan_dma_mem.sv#L180) · [Khởi tạo QoS HPC0](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/ip/realesrgan_aes_soc_zynq_ultra_ps_e_0_0/psu_init.c#L11146) · [AMD PG201, DDR traffic class](https://docs.amd.com/r/en-US/pg201-zynq-ultrascale-plus-processing-system/DDR-Traffic-Class)

### Ước lượng tải, cùng workload

HWH ghi clock DRAM `1066,656006 MHz` và bus vật lý 64 bit, tương ứng trần thô khoảng **17,07 GB/s** cho DDR dùng chung. Con số này dựa trên cấu hình, không tính làm tươi, tranh chấp bank, chuyển đọc/ghi hay khả năng duy trì tải. Cổng HPC0 phía SmartConnect đã rộng 128 bit. Ở 166,67 MHz, trần một chiều phía IP là **1,33 GB/s** với DMA 64 bit và **2,67 GB/s** với DMA 128 bit. Ở gần 200 MHz, hai giá trị là **1,60** và **3,20 GB/s**. Đây là tốc độ cổng lý tưởng. DMA hiện phát tuần tự và DDR là tài nguyên chung. [Clock DDR trong HWH](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/hw_handoff/realesrgan_aes_soc.hwh#L2367) · [Bus vật lý DDR](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/hw_handoff/realesrgan_aes_soc.hwh#L2746) · [Cổng DMA và DDR trong HDL](../Vivado/project/project.gen/realesrgan_aes_soc/bd/realesrgan_aes_soc/synth/realesrgan_aes_soc.v#L61)

| Workload tính theo driver hiện tại | Luồng model hữu ích | Workspace |
|---|---:|---|
| ROI 112×76, 1 tile | 16,82 MB | Cần 5.583.872 byte, tối đa 1.310.720 byte đầu có thể vào URAM nội bộ. |
| ROI 256×256, 1 tile | 16,82 MB | Cần 42.991.616 byte, phần ngoài prefix URAM là 41.680.896 byte. |
| Frame 640×360, 6 tile | 100,93 MB mỗi frame | Bộ nhớ được tái dùng giữa các tile, còn tham số được nạp lại trong từng job tile. |

Các số workspace là dung lượng địa chỉ. Dữ liệu trung gian có thể được đọc/ghi nhiều lần qua các lớp nên cần đo số byte thật trên bus. Nâng độ rộng có thể tập trung lưu lượng vào khoảng thời gian ngắn hơn và làm tăng tải trung bình nếu hệ thống hoàn thành nhiều tile hơn mỗi giây. [Công thức workspace](../ip/realesrgan_x2plus/ABI.md#L39) · [Driver chia tile](../kv260_sd_deploy/sd_card_root/demo/hw_driver.py#L421) · [Luồng tham số](../ip/realesrgan_x2plus/ABI.md#L29)

### So sánh A/B ở cấp SoC

1. Dùng bitstream 64 bit làm đối chứng và giữ cùng clock thực, model, ROI, workspace, dữ liệu đầu vào. Khi đổi sang DMA 128 bit, so trước ở cùng giới hạn **512 byte mỗi burst** gồm 64 beat × 8 byte và 32 beat × 16 byte. Sau đó mới so thêm burst 1.024 byte để thấy riêng tác động của chiều dài burst.
2. Đo Real-ESRGAN một mình và cùng tải CPU/SD/Ethernet đại diện. Nếu cần chạy AES song song trong thiết kế tương lai, thêm phép đo concurrent riêng vì demo mặc định đang chạy tuần tự. So thời gian inference, thời gian toàn pipeline kể cả AES, p95/p99 của latency truy cập điều khiển và tốc độ tải qua mạng/SD.
3. Đếm byte đọc/ghi và chu kỳ chờ tại cổng AXI DMA hoặc dùng monitor DDR để xem throughput và latency theo cổng. Đối chiếu sau route vì bộ ghép dữ liệu, mux và cache rộng hơn có thể thay đổi xung đạt được. Nếu thấy tải nền chậm đi, giữ giới hạn burst theo byte hoặc thêm giới hạn tốc độ phát yêu cầu dựa trên kết quả đo. [AMD UG1085, monitor DDR](https://docs.amd.com/r/en-US/ug1085-zynq-ultrascale-trm/System-Block-Diagram)

Chưa có phép đo A/B 64/128 bit dưới tải đồng thời trên board. Ứng viên thử trước là cấp 128 bit từ cache cho bộ nạp Conv trong khi giữ cổng AXI ngoài 64 bit. Cách này giữ trần tốc độ cổng hiện tại và giảm bắt tay nội bộ. Mức chiếm dụng DDR thực tế vẫn cần đo vì bộ nạp nhanh hơn có thể phát thêm burst mỗi giây.

## Phép kiểm tra nhanh đã chạy

| Kiểm tra | Kết quả |
|---|---|
| Vivado `xvlog` | Phân tích thành công 21 file RTL của hai IP cùng HDL top SoC và wrapper. |
| Script Python đối chiếu HDL/HWH/BD | Qua phần độ rộng của 318 kết nối, 151 net có nguồn và đích, cùng hai bảng địa chỉ. |
| AES ghi đồng thời AW/W | PASS trong hai test đối chứng. |
| AES ghi W trước AW và giữ BREADY thấp | Cả hai test tái hiện lỗi như bảng trên. |
| AES đọc khi giữ RREADY thấp | Xác nhận `RDATA` thay đổi trước bắt tay. |
| AES vector qua AXI-Lite và kiểm tra địa chỉ | PASS ciphertext/tag. Xác nhận `0x0104` và `0x0004` trùng register. |
| Real-ESRGAN CSR | PASS ID `0x31583252`, STATUS idle, ghi WIDTH với W trước AW và giữ phản hồi B ổn định khi BREADY thấp. |

Các ca hành vi chạy ở mức RTL IP bằng Icarus `vvp`. Bản `iverilog` trên Windows trả mã access violation sau khi đã tạo file mô phỏng. Kết quả lấy từ kiểm tra và mã thoát của `vvp`. Lượt rà giới hạn ở đọc code, đối chiếu kết nối và smoke test. Chưa mô phỏng toàn SoC với PS/DDR, chưa chạy lại synthesis/implementation và chưa thử bo mạch.
