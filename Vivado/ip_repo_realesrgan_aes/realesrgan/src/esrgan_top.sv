`timescale 1ns / 1ps

module esrgan_top #(
    parameter integer LOCAL_WORKSPACE_BYTES = 1310720,
    parameter integer PIXELS_PER_CYCLE      = 4,
    parameter integer READ_BURST_BEATS      = 64
) (
    input  logic        aclk,
    input  logic        aresetn,
    output logic        irq,

    // AXI4-Lite slave interface
    input  logic [7:0]  s_axi_awaddr,
    input  logic [2:0]  s_axi_awprot,
    input  logic        s_axi_awvalid,
    output logic        s_axi_awready,
    input  logic [31:0] s_axi_wdata,
    input  logic [3:0]  s_axi_wstrb,
    input  logic        s_axi_wvalid,
    output logic        s_axi_wready,
    output logic [1:0]  s_axi_bresp,
    output logic        s_axi_bvalid,
    input  logic        s_axi_bready,
    input  logic [7:0]  s_axi_araddr,
    input  logic [2:0]  s_axi_arprot,
    input  logic        s_axi_arvalid,
    output logic        s_axi_arready,
    output logic [31:0] s_axi_rdata,
    output logic [1:0]  s_axi_rresp,
    output logic        s_axi_rvalid,
    input  logic        s_axi_rready,

    // AXI4 64-bit Master interface
    output logic [31:0] m_axi_awaddr,
    output logic [7:0]  m_axi_awlen,
    output logic [2:0]  m_axi_awsize,
    output logic [1:0]  m_axi_awburst,
    output logic [2:0]  m_axi_awprot,
    output logic [3:0]  m_axi_awcache,
    output logic        m_axi_awlock,
    output logic [3:0]  m_axi_awqos,
    output logic        m_axi_awvalid,
    input  logic        m_axi_awready,
    output logic [63:0] m_axi_wdata,
    output logic [7:0]  m_axi_wstrb,
    output logic        m_axi_wlast,
    output logic        m_axi_wvalid,
    input  logic        m_axi_wready,
    input  logic [1:0]  m_axi_bresp,
    input  logic        m_axi_bvalid,
    output logic        m_axi_bready,
    output logic [31:0] m_axi_araddr,
    output logic [7:0]  m_axi_arlen,
    output logic [2:0]  m_axi_arsize,
    output logic [1:0]  m_axi_arburst,
    output logic [2:0]  m_axi_arprot,
    output logic [3:0]  m_axi_arcache,
    output logic        m_axi_arlock,
    output logic [3:0]  m_axi_arqos,
    output logic        m_axi_arvalid,
    input  logic        m_axi_arready,
    input  logic [63:0] m_axi_rdata,
    input  logic [1:0]  m_axi_rresp,
    input  logic        m_axi_rlast,
    input  logic        m_axi_rvalid,
    output logic        m_axi_rready
);

    // =========================================================================
    // 1. Parameter Guard & Interconnect Signals
    // =========================================================================
    generate
        if (PIXELS_PER_CYCLE != 4) begin : gen_bad_pixels_per_cycle
`ifdef SYNTHESIS
            $fatal(1, "esrgan_top: PIXELS_PER_CYCLE must be 4 (fixed 4-pixel datapath)");
`else
            initial $fatal(1, "esrgan_top: PIXELS_PER_CYCLE must be 4 (fixed 4-pixel datapath)");
`endif
        end
    endgenerate

    logic        busy, done_pulse, err_pulse, start_pulse;
    logic [31:0] err_code, layer_index;
    logic [31:0] model_base, model_bytes, workspace_base, workspace_bytes;
    logic [31:0] input_base, output_base, width, height, input_stride, output_stride;

    logic        conv_cmd_valid, conv_cmd_ready, conv_done, conv_failed, conv_fail_model;
    logic [9:0]  conv_img_w, conv_img_h;
    logic [18:0] conv_plane_size;
    logic [3:0]  conv_cin_groups;
    logic [7:0]  conv_actual_cin;
    logic [2:0]  conv_cout_groups;
    logic [6:0]  conv_actual_cout;
    logic [31:0] conv_param_ptr_in, conv_param_limit, conv_param_ptr_out;
    logic [31:0] conv_src0, conv_src1, conv_src2, conv_src3, conv_src4, conv_dst;

    logic        mem_req_valid, mem_req_ready, mem_req_write, mem_req_is_ws, mem_req_is_rgb;
    logic [31:0] mem_req_addr, mem_req_read_limit;
    logic [63:0] mem_req_wdata, mem_rsp_rdata;
    logic [7:0]  mem_req_wstrb;
    logic        mem_rsp_valid, mem_rsp_error, mem_rsp_oob;

    logic        c_mem_req_valid, c_mem_req_write, c_mem_req_is_ws;
    logic [31:0] c_mem_req_addr, c_mem_req_read_limit;
    logic [63:0] c_mem_req_wdata;
    logic [7:0]  c_mem_req_wstrb;

    // =========================================================================
    // 2. Core Subsystems (CSR, DMA/URAM, Hardwired Ctrl, Conv Engine)
    // =========================================================================
    esrgan_csr u_csr (
        .aclk            (aclk),
        .aresetn         (aresetn),
        .busy            (busy),
        .done_pulse      (done_pulse),
        .err_pulse       (err_pulse),
        .err_code        (err_code),
        .layer_index     (layer_index),
        .start_pulse     (start_pulse),
        .irq             (irq),
        .model_base      (model_base),
        .model_bytes     (model_bytes),
        .workspace_base  (workspace_base),
        .workspace_bytes (workspace_bytes),
        .input_base      (input_base),
        .output_base     (output_base),
        .width           (width),
        .height          (height),
        .input_stride    (input_stride),
        .output_stride   (output_stride),
        .s_axi_awaddr    (s_axi_awaddr),
        .s_axi_awprot    (s_axi_awprot),
        .s_axi_awvalid   (s_axi_awvalid),
        .s_axi_awready   (s_axi_awready),
        .s_axi_wdata     (s_axi_wdata),
        .s_axi_wstrb     (s_axi_wstrb),
        .s_axi_wvalid    (s_axi_wvalid),
        .s_axi_wready    (s_axi_wready),
        .s_axi_bresp     (s_axi_bresp),
        .s_axi_bvalid    (s_axi_bvalid),
        .s_axi_bready    (s_axi_bready),
        .s_axi_araddr    (s_axi_araddr),
        .s_axi_arprot    (s_axi_arprot),
        .s_axi_arvalid   (s_axi_arvalid),
        .s_axi_arready   (s_axi_arready),
        .s_axi_rdata     (s_axi_rdata),
        .s_axi_rresp     (s_axi_rresp),
        .s_axi_rvalid    (s_axi_rvalid),
        .s_axi_rready    (s_axi_rready)
    );

    esrgan_dma_mem #(
        .LOCAL_WORKSPACE_BYTES (LOCAL_WORKSPACE_BYTES),
        .READ_BURST_BEATS      (READ_BURST_BEATS)
    ) u_dma_mem (
        .aclk           (aclk),
        .aresetn        (aresetn),
        .cache_flush    (start_pulse),
        .workspace_base (workspace_base),
        .req_valid      (mem_req_valid),
        .req_ready      (mem_req_ready),
        .req_write      (mem_req_write),
        .req_is_ws      (mem_req_is_ws),
        .req_is_rgb     (mem_req_is_rgb),
        .req_addr       (mem_req_addr),
        .req_read_limit (mem_req_read_limit),
        .req_wdata      (mem_req_wdata),
        .req_wstrb      (mem_req_wstrb),
        .rsp_valid      (mem_rsp_valid),
        .rsp_error      (mem_rsp_error),
        .rsp_oob        (mem_rsp_oob),
        .rsp_rdata      (mem_rsp_rdata),
        .m_axi_awaddr   (m_axi_awaddr),
        .m_axi_awlen    (m_axi_awlen),
        .m_axi_awsize   (m_axi_awsize),
        .m_axi_awburst  (m_axi_awburst),
        .m_axi_awprot   (m_axi_awprot),
        .m_axi_awcache  (m_axi_awcache),
        .m_axi_awlock   (m_axi_awlock),
        .m_axi_awqos    (m_axi_awqos),
        .m_axi_awvalid  (m_axi_awvalid),
        .m_axi_awready  (m_axi_awready),
        .m_axi_wdata    (m_axi_wdata),
        .m_axi_wstrb    (m_axi_wstrb),
        .m_axi_wlast    (m_axi_wlast),
        .m_axi_wvalid   (m_axi_wvalid),
        .m_axi_wready   (m_axi_wready),
        .m_axi_bresp    (m_axi_bresp),
        .m_axi_bvalid   (m_axi_bvalid),
        .m_axi_bready   (m_axi_bready),
        .m_axi_araddr   (m_axi_araddr),
        .m_axi_arlen    (m_axi_arlen),
        .m_axi_arsize   (m_axi_arsize),
        .m_axi_arburst  (m_axi_arburst),
        .m_axi_arprot   (m_axi_arprot),
        .m_axi_arcache  (m_axi_arcache),
        .m_axi_arlock   (m_axi_arlock),
        .m_axi_arqos    (m_axi_arqos),
        .m_axi_arvalid  (m_axi_arvalid),
        .m_axi_arready  (m_axi_arready),
        .m_axi_rdata    (m_axi_rdata),
        .m_axi_rresp    (m_axi_rresp),
        .m_axi_rlast    (m_axi_rlast),
        .m_axi_rvalid   (m_axi_rvalid),
        .m_axi_rready   (m_axi_rready)
    );

    esrgan_ctrl u_ctrl (
        .clk                  (aclk),
        .rst_n                (aresetn),
        .start_pulse          (start_pulse),
        .model_base           (model_base),
        .model_bytes          (model_bytes),
        .workspace_base       (workspace_base),
        .workspace_bytes      (workspace_bytes),
        .input_base           (input_base),
        .output_base          (output_base),
        .width                (width),
        .height               (height),
        .input_stride         (input_stride),
        .output_stride        (output_stride),
        .busy                 (busy),
        .done_pulse           (done_pulse),
        .err_pulse            (err_pulse),
        .err_code             (err_code),
        .layer_index          (layer_index),
        .conv_cmd_valid       (conv_cmd_valid),
        .conv_cmd_ready       (conv_cmd_ready),
        .conv_img_w           (conv_img_w),
        .conv_img_h           (conv_img_h),
        .conv_plane_size      (conv_plane_size),
        .conv_cin_groups      (conv_cin_groups),
        .conv_actual_cin      (conv_actual_cin),
        .conv_cout_groups     (conv_cout_groups),
        .conv_actual_cout     (conv_actual_cout),
        .conv_param_ptr_in    (conv_param_ptr_in),
        .conv_param_limit     (conv_param_limit),
        .conv_src0            (conv_src0),
        .conv_src1            (conv_src1),
        .conv_src2            (conv_src2),
        .conv_src3            (conv_src3),
        .conv_src4            (conv_src4),
        .conv_dst             (conv_dst),
        .conv_done            (conv_done),
        .conv_failed          (conv_failed),
        .conv_fail_model      (conv_fail_model),
        .conv_param_ptr_out   (conv_param_ptr_out),
        .mem_req_valid        (mem_req_valid),
        .mem_req_ready        (mem_req_ready),
        .mem_req_write        (mem_req_write),
        .mem_req_is_ws        (mem_req_is_ws),
        .mem_req_is_rgb       (mem_req_is_rgb),
        .mem_req_addr         (mem_req_addr),
        .mem_req_read_limit   (mem_req_read_limit),
        .mem_req_wdata        (mem_req_wdata),
        .mem_req_wstrb        (mem_req_wstrb),
        .mem_rsp_valid        (mem_rsp_valid),
        .mem_rsp_error        (mem_rsp_error),
        .mem_rsp_oob          (mem_rsp_oob),
        .mem_rsp_rdata        (mem_rsp_rdata),
        .c_mem_req_valid      (c_mem_req_valid),
        .c_mem_req_write      (c_mem_req_write),
        .c_mem_req_is_ws      (c_mem_req_is_ws),
        .c_mem_req_addr       (c_mem_req_addr),
        .c_mem_req_read_limit (c_mem_req_read_limit),
        .c_mem_req_wdata      (c_mem_req_wdata),
        .c_mem_req_wstrb      (c_mem_req_wstrb)
    );

    esrgan_conv_engine u_conv (
        .clk                (aclk),
        .rst_n              (aresetn),
        .cmd_valid          (conv_cmd_valid),
        .cmd_ready          (conv_cmd_ready),
        .img_w              (conv_img_w),
        .img_h              (conv_img_h),
        .plane_size         (conv_plane_size),
        .cin_groups         (conv_cin_groups),
        .actual_cin         (conv_actual_cin),
        .cout_groups        (conv_cout_groups),
        .actual_cout        (conv_actual_cout),
        .param_ptr_in       (conv_param_ptr_in),
        .param_limit        (conv_param_limit),
        .src_base0          (conv_src0),
        .src_base1          (conv_src1),
        .src_base2          (conv_src2),
        .src_base3          (conv_src3),
        .src_base4          (conv_src4),
        .dst_base           (conv_dst),
        .done               (conv_done),
        .failed             (conv_failed),
        .fail_model         (conv_fail_model),
        .param_ptr_out      (conv_param_ptr_out),
        .mem_req_valid      (c_mem_req_valid),
        .mem_req_ready      (mem_req_ready),
        .mem_req_write      (c_mem_req_write),
        .mem_req_is_ws      (c_mem_req_is_ws),
        .mem_req_addr       (c_mem_req_addr),
        .mem_req_read_limit (c_mem_req_read_limit),
        .mem_req_wdata      (c_mem_req_wdata),
        .mem_req_wstrb      (c_mem_req_wstrb),
        .mem_rsp_valid      (mem_rsp_valid),
        .mem_rsp_error      (mem_rsp_error),
        .mem_rsp_oob        (mem_rsp_oob),
        .mem_rsp_rdata      (mem_rsp_rdata)
    );

endmodule
