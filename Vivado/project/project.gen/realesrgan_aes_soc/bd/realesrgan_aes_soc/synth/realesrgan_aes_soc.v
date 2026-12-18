//Copyright 1986-2022 Xilinx, Inc. All Rights Reserved.
//Copyright 2022-2025 Advanced Micro Devices, Inc. All Rights Reserved.
//--------------------------------------------------------------------------------
//Tool Version: Vivado v.2025.2 (win64) Build 6299465 Fri Nov 14 19:35:11 GMT 2025
//Date        : Wed Dec  9 05:19:07 2026
//Host        : Ngoclaptop running 64-bit major release  (build 9200)
//Command     : generate_target realesrgan_aes_soc.bd
//Design      : realesrgan_aes_soc
//Purpose     : IP block netlist
//--------------------------------------------------------------------------------
`timescale 1 ps / 1 ps

(* CORE_GENERATION_INFO = "realesrgan_aes_soc,IP_Integrator,{x_ipVendor=xilinx.com,x_ipLibrary=BlockDiagram,x_ipName=realesrgan_aes_soc,x_ipVersion=1.00.a,x_ipLanguage=VERILOG,numBlks=6,numReposBlks=6,numNonXlnxBlks=2,numHierBlks=0,maxHierDepth=0,numSysgenBlks=0,numHlsBlks=0,numHdlrefBlks=0,numPkgbdBlks=0,bdsource=USER,synth_mode=None}" *) (* HW_HANDOFF = "realesrgan_aes_soc.hwdef" *) 
module realesrgan_aes_soc
   ();

  wire [15:0]aes_control_ARADDR;
  wire [2:0]aes_control_ARPROT;
  wire aes_control_ARREADY;
  wire aes_control_ARVALID;
  wire [15:0]aes_control_AWADDR;
  wire [2:0]aes_control_AWPROT;
  wire aes_control_AWREADY;
  wire aes_control_AWVALID;
  wire aes_control_BREADY;
  wire [1:0]aes_control_BRESP;
  wire aes_control_BVALID;
  wire [31:0]aes_control_RDATA;
  wire aes_control_RREADY;
  wire [1:0]aes_control_RRESP;
  wire aes_control_RVALID;
  wire [31:0]aes_control_WDATA;
  wire aes_control_WREADY;
  wire [3:0]aes_control_WSTRB;
  wire aes_control_WVALID;
  wire [48:0]ddr_access_ARADDR;
  wire [1:0]ddr_access_ARBURST;
  wire [3:0]ddr_access_ARCACHE;
  wire [7:0]ddr_access_ARLEN;
  wire [0:0]ddr_access_ARLOCK;
  wire [2:0]ddr_access_ARPROT;
  wire [3:0]ddr_access_ARQOS;
  wire ddr_access_ARREADY;
  wire [2:0]ddr_access_ARSIZE;
  wire [15:0]ddr_access_ARUSER;
  wire ddr_access_ARVALID;
  wire [48:0]ddr_access_AWADDR;
  wire [1:0]ddr_access_AWBURST;
  wire [3:0]ddr_access_AWCACHE;
  wire [7:0]ddr_access_AWLEN;
  wire [0:0]ddr_access_AWLOCK;
  wire [2:0]ddr_access_AWPROT;
  wire [3:0]ddr_access_AWQOS;
  wire ddr_access_AWREADY;
  wire [2:0]ddr_access_AWSIZE;
  wire [15:0]ddr_access_AWUSER;
  wire ddr_access_AWVALID;
  wire ddr_access_BREADY;
  wire [1:0]ddr_access_BRESP;
  wire ddr_access_BVALID;
  wire [127:0]ddr_access_RDATA;
  wire ddr_access_RLAST;
  wire ddr_access_RREADY;
  wire [1:0]ddr_access_RRESP;
  wire ddr_access_RVALID;
  wire [127:0]ddr_access_WDATA;
  wire ddr_access_WLAST;
  wire ddr_access_WREADY;
  wire [15:0]ddr_access_WSTRB;
  wire ddr_access_WVALID;
  wire [0:0]peripheral_resetn;
  wire [0:0]peripheral_resetn_200M;
  wire pl_clk0;
  wire pl_clk1;
  wire pl_resetn0;
  wire [39:0]ps_control_ARADDR;
  wire [1:0]ps_control_ARBURST;
  wire [3:0]ps_control_ARCACHE;
  wire [15:0]ps_control_ARID;
  wire [7:0]ps_control_ARLEN;
  wire ps_control_ARLOCK;
  wire [2:0]ps_control_ARPROT;
  wire [3:0]ps_control_ARQOS;
  wire ps_control_ARREADY;
  wire [2:0]ps_control_ARSIZE;
  wire [15:0]ps_control_ARUSER;
  wire ps_control_ARVALID;
  wire [39:0]ps_control_AWADDR;
  wire [1:0]ps_control_AWBURST;
  wire [3:0]ps_control_AWCACHE;
  wire [15:0]ps_control_AWID;
  wire [7:0]ps_control_AWLEN;
  wire ps_control_AWLOCK;
  wire [2:0]ps_control_AWPROT;
  wire [3:0]ps_control_AWQOS;
  wire ps_control_AWREADY;
  wire [2:0]ps_control_AWSIZE;
  wire [15:0]ps_control_AWUSER;
  wire ps_control_AWVALID;
  wire [15:0]ps_control_BID;
  wire ps_control_BREADY;
  wire [1:0]ps_control_BRESP;
  wire ps_control_BVALID;
  wire [127:0]ps_control_RDATA;
  wire [15:0]ps_control_RID;
  wire ps_control_RLAST;
  wire ps_control_RREADY;
  wire [1:0]ps_control_RRESP;
  wire ps_control_RVALID;
  wire [127:0]ps_control_WDATA;
  wire ps_control_WLAST;
  wire ps_control_WREADY;
  wire [15:0]ps_control_WSTRB;
  wire ps_control_WVALID;
  wire [7:0]sr_control_ARADDR;
  wire [2:0]sr_control_ARPROT;
  wire sr_control_ARREADY;
  wire sr_control_ARVALID;
  wire [7:0]sr_control_AWADDR;
  wire [2:0]sr_control_AWPROT;
  wire sr_control_AWREADY;
  wire sr_control_AWVALID;
  wire sr_control_BREADY;
  wire [1:0]sr_control_BRESP;
  wire sr_control_BVALID;
  wire [31:0]sr_control_RDATA;
  wire sr_control_RREADY;
  wire [1:0]sr_control_RRESP;
  wire sr_control_RVALID;
  wire [31:0]sr_control_WDATA;
  wire sr_control_WREADY;
  wire [3:0]sr_control_WSTRB;
  wire sr_control_WVALID;
  wire [31:0]sr_dma_ARADDR;
  wire [1:0]sr_dma_ARBURST;
  wire [3:0]sr_dma_ARCACHE;
  wire [7:0]sr_dma_ARLEN;
  wire sr_dma_ARLOCK;
  wire [2:0]sr_dma_ARPROT;
  wire [3:0]sr_dma_ARQOS;
  wire sr_dma_ARREADY;
  wire [2:0]sr_dma_ARSIZE;
  wire sr_dma_ARVALID;
  wire [31:0]sr_dma_AWADDR;
  wire [1:0]sr_dma_AWBURST;
  wire [3:0]sr_dma_AWCACHE;
  wire [7:0]sr_dma_AWLEN;
  wire sr_dma_AWLOCK;
  wire [2:0]sr_dma_AWPROT;
  wire [3:0]sr_dma_AWQOS;
  wire sr_dma_AWREADY;
  wire [2:0]sr_dma_AWSIZE;
  wire sr_dma_AWVALID;
  wire sr_dma_BREADY;
  wire [1:0]sr_dma_BRESP;
  wire sr_dma_BVALID;
  wire [63:0]sr_dma_RDATA;
  wire sr_dma_RLAST;
  wire sr_dma_RREADY;
  wire [1:0]sr_dma_RRESP;
  wire sr_dma_RVALID;
  wire [63:0]sr_dma_WDATA;
  wire sr_dma_WLAST;
  wire sr_dma_WREADY;
  wire [7:0]sr_dma_WSTRB;
  wire sr_dma_WVALID;
  wire sr_irq;

  realesrgan_aes_soc_R_ESRGAN_ACCELERATOR_1 R_ESRGAN_ACCELERATOR
       (.aclk(pl_clk1),
        .aresetn(peripheral_resetn_200M),
        .irq(sr_irq),
        .m_axi_araddr(sr_dma_ARADDR),
        .m_axi_arburst(sr_dma_ARBURST),
        .m_axi_arcache(sr_dma_ARCACHE),
        .m_axi_arlen(sr_dma_ARLEN),
        .m_axi_arlock(sr_dma_ARLOCK),
        .m_axi_arprot(sr_dma_ARPROT),
        .m_axi_arqos(sr_dma_ARQOS),
        .m_axi_arready(sr_dma_ARREADY),
        .m_axi_arsize(sr_dma_ARSIZE),
        .m_axi_arvalid(sr_dma_ARVALID),
        .m_axi_awaddr(sr_dma_AWADDR),
        .m_axi_awburst(sr_dma_AWBURST),
        .m_axi_awcache(sr_dma_AWCACHE),
        .m_axi_awlen(sr_dma_AWLEN),
        .m_axi_awlock(sr_dma_AWLOCK),
        .m_axi_awprot(sr_dma_AWPROT),
        .m_axi_awqos(sr_dma_AWQOS),
        .m_axi_awready(sr_dma_AWREADY),
        .m_axi_awsize(sr_dma_AWSIZE),
        .m_axi_awvalid(sr_dma_AWVALID),
        .m_axi_bready(sr_dma_BREADY),
        .m_axi_bresp(sr_dma_BRESP),
        .m_axi_bvalid(sr_dma_BVALID),
        .m_axi_rdata(sr_dma_RDATA),
        .m_axi_rlast(sr_dma_RLAST),
        .m_axi_rready(sr_dma_RREADY),
        .m_axi_rresp(sr_dma_RRESP),
        .m_axi_rvalid(sr_dma_RVALID),
        .m_axi_wdata(sr_dma_WDATA),
        .m_axi_wlast(sr_dma_WLAST),
        .m_axi_wready(sr_dma_WREADY),
        .m_axi_wstrb(sr_dma_WSTRB),
        .m_axi_wvalid(sr_dma_WVALID),
        .s_axi_araddr(sr_control_ARADDR),
        .s_axi_arprot(sr_control_ARPROT),
        .s_axi_arready(sr_control_ARREADY),
        .s_axi_arvalid(sr_control_ARVALID),
        .s_axi_awaddr(sr_control_AWADDR),
        .s_axi_awprot(sr_control_AWPROT),
        .s_axi_awready(sr_control_AWREADY),
        .s_axi_awvalid(sr_control_AWVALID),
        .s_axi_bready(sr_control_BREADY),
        .s_axi_bresp(sr_control_BRESP),
        .s_axi_bvalid(sr_control_BVALID),
        .s_axi_rdata(sr_control_RDATA),
        .s_axi_rready(sr_control_RREADY),
        .s_axi_rresp(sr_control_RRESP),
        .s_axi_rvalid(sr_control_RVALID),
        .s_axi_wdata(sr_control_WDATA),
        .s_axi_wready(sr_control_WREADY),
        .s_axi_wstrb(sr_control_WSTRB),
        .s_axi_wvalid(sr_control_WVALID));
  realesrgan_aes_soc_aes_final_ip_0_1 aes_final_ip_0
       (.s00_axi_aclk(pl_clk0),
        .s00_axi_araddr(aes_control_ARADDR),
        .s00_axi_aresetn(peripheral_resetn),
        .s00_axi_arprot(aes_control_ARPROT),
        .s00_axi_arready(aes_control_ARREADY),
        .s00_axi_arvalid(aes_control_ARVALID),
        .s00_axi_awaddr(aes_control_AWADDR),
        .s00_axi_awprot(aes_control_AWPROT),
        .s00_axi_awready(aes_control_AWREADY),
        .s00_axi_awvalid(aes_control_AWVALID),
        .s00_axi_bready(aes_control_BREADY),
        .s00_axi_bresp(aes_control_BRESP),
        .s00_axi_bvalid(aes_control_BVALID),
        .s00_axi_rdata(aes_control_RDATA),
        .s00_axi_rready(aes_control_RREADY),
        .s00_axi_rresp(aes_control_RRESP),
        .s00_axi_rvalid(aes_control_RVALID),
        .s00_axi_wdata(aes_control_WDATA),
        .s00_axi_wready(aes_control_WREADY),
        .s00_axi_wstrb(aes_control_WSTRB),
        .s00_axi_wvalid(aes_control_WVALID));
  realesrgan_aes_soc_axi_smc_0 axi_smc
       (.M00_AXI_araddr(sr_control_ARADDR),
        .M00_AXI_arprot(sr_control_ARPROT),
        .M00_AXI_arready(sr_control_ARREADY),
        .M00_AXI_arvalid(sr_control_ARVALID),
        .M00_AXI_awaddr(sr_control_AWADDR),
        .M00_AXI_awprot(sr_control_AWPROT),
        .M00_AXI_awready(sr_control_AWREADY),
        .M00_AXI_awvalid(sr_control_AWVALID),
        .M00_AXI_bready(sr_control_BREADY),
        .M00_AXI_bresp(sr_control_BRESP),
        .M00_AXI_bvalid(sr_control_BVALID),
        .M00_AXI_rdata(sr_control_RDATA),
        .M00_AXI_rready(sr_control_RREADY),
        .M00_AXI_rresp(sr_control_RRESP),
        .M00_AXI_rvalid(sr_control_RVALID),
        .M00_AXI_wdata(sr_control_WDATA),
        .M00_AXI_wready(sr_control_WREADY),
        .M00_AXI_wstrb(sr_control_WSTRB),
        .M00_AXI_wvalid(sr_control_WVALID),
        .M01_AXI_araddr(aes_control_ARADDR),
        .M01_AXI_arprot(aes_control_ARPROT),
        .M01_AXI_arready(aes_control_ARREADY),
        .M01_AXI_arvalid(aes_control_ARVALID),
        .M01_AXI_awaddr(aes_control_AWADDR),
        .M01_AXI_awprot(aes_control_AWPROT),
        .M01_AXI_awready(aes_control_AWREADY),
        .M01_AXI_awvalid(aes_control_AWVALID),
        .M01_AXI_bready(aes_control_BREADY),
        .M01_AXI_bresp(aes_control_BRESP),
        .M01_AXI_bvalid(aes_control_BVALID),
        .M01_AXI_rdata(aes_control_RDATA),
        .M01_AXI_rready(aes_control_RREADY),
        .M01_AXI_rresp(aes_control_RRESP),
        .M01_AXI_rvalid(aes_control_RVALID),
        .M01_AXI_wdata(aes_control_WDATA),
        .M01_AXI_wready(aes_control_WREADY),
        .M01_AXI_wstrb(aes_control_WSTRB),
        .M01_AXI_wvalid(aes_control_WVALID),
        .M02_AXI_araddr(ddr_access_ARADDR),
        .M02_AXI_arburst(ddr_access_ARBURST),
        .M02_AXI_arcache(ddr_access_ARCACHE),
        .M02_AXI_arlen(ddr_access_ARLEN),
        .M02_AXI_arlock(ddr_access_ARLOCK),
        .M02_AXI_arprot(ddr_access_ARPROT),
        .M02_AXI_arqos(ddr_access_ARQOS),
        .M02_AXI_arready(ddr_access_ARREADY),
        .M02_AXI_arsize(ddr_access_ARSIZE),
        .M02_AXI_aruser(ddr_access_ARUSER),
        .M02_AXI_arvalid(ddr_access_ARVALID),
        .M02_AXI_awaddr(ddr_access_AWADDR),
        .M02_AXI_awburst(ddr_access_AWBURST),
        .M02_AXI_awcache(ddr_access_AWCACHE),
        .M02_AXI_awlen(ddr_access_AWLEN),
        .M02_AXI_awlock(ddr_access_AWLOCK),
        .M02_AXI_awprot(ddr_access_AWPROT),
        .M02_AXI_awqos(ddr_access_AWQOS),
        .M02_AXI_awready(ddr_access_AWREADY),
        .M02_AXI_awsize(ddr_access_AWSIZE),
        .M02_AXI_awuser(ddr_access_AWUSER),
        .M02_AXI_awvalid(ddr_access_AWVALID),
        .M02_AXI_bready(ddr_access_BREADY),
        .M02_AXI_bresp(ddr_access_BRESP),
        .M02_AXI_bvalid(ddr_access_BVALID),
        .M02_AXI_rdata(ddr_access_RDATA),
        .M02_AXI_rlast(ddr_access_RLAST),
        .M02_AXI_rready(ddr_access_RREADY),
        .M02_AXI_rresp(ddr_access_RRESP),
        .M02_AXI_rvalid(ddr_access_RVALID),
        .M02_AXI_wdata(ddr_access_WDATA),
        .M02_AXI_wlast(ddr_access_WLAST),
        .M02_AXI_wready(ddr_access_WREADY),
        .M02_AXI_wstrb(ddr_access_WSTRB),
        .M02_AXI_wvalid(ddr_access_WVALID),
        .S00_AXI_araddr(ps_control_ARADDR),
        .S00_AXI_arburst(ps_control_ARBURST),
        .S00_AXI_arcache(ps_control_ARCACHE),
        .S00_AXI_arid(ps_control_ARID),
        .S00_AXI_arlen(ps_control_ARLEN),
        .S00_AXI_arlock(ps_control_ARLOCK),
        .S00_AXI_arprot(ps_control_ARPROT),
        .S00_AXI_arqos(ps_control_ARQOS),
        .S00_AXI_arready(ps_control_ARREADY),
        .S00_AXI_arsize(ps_control_ARSIZE),
        .S00_AXI_aruser(ps_control_ARUSER),
        .S00_AXI_arvalid(ps_control_ARVALID),
        .S00_AXI_awaddr(ps_control_AWADDR),
        .S00_AXI_awburst(ps_control_AWBURST),
        .S00_AXI_awcache(ps_control_AWCACHE),
        .S00_AXI_awid(ps_control_AWID),
        .S00_AXI_awlen(ps_control_AWLEN),
        .S00_AXI_awlock(ps_control_AWLOCK),
        .S00_AXI_awprot(ps_control_AWPROT),
        .S00_AXI_awqos(ps_control_AWQOS),
        .S00_AXI_awready(ps_control_AWREADY),
        .S00_AXI_awsize(ps_control_AWSIZE),
        .S00_AXI_awuser(ps_control_AWUSER),
        .S00_AXI_awvalid(ps_control_AWVALID),
        .S00_AXI_bid(ps_control_BID),
        .S00_AXI_bready(ps_control_BREADY),
        .S00_AXI_bresp(ps_control_BRESP),
        .S00_AXI_bvalid(ps_control_BVALID),
        .S00_AXI_rdata(ps_control_RDATA),
        .S00_AXI_rid(ps_control_RID),
        .S00_AXI_rlast(ps_control_RLAST),
        .S00_AXI_rready(ps_control_RREADY),
        .S00_AXI_rresp(ps_control_RRESP),
        .S00_AXI_rvalid(ps_control_RVALID),
        .S00_AXI_wdata(ps_control_WDATA),
        .S00_AXI_wlast(ps_control_WLAST),
        .S00_AXI_wready(ps_control_WREADY),
        .S00_AXI_wstrb(ps_control_WSTRB),
        .S00_AXI_wvalid(ps_control_WVALID),
        .S01_AXI_araddr(sr_dma_ARADDR),
        .S01_AXI_arburst(sr_dma_ARBURST),
        .S01_AXI_arcache(sr_dma_ARCACHE),
        .S01_AXI_arlen(sr_dma_ARLEN),
        .S01_AXI_arlock(sr_dma_ARLOCK),
        .S01_AXI_arprot(sr_dma_ARPROT),
        .S01_AXI_arqos(sr_dma_ARQOS),
        .S01_AXI_arready(sr_dma_ARREADY),
        .S01_AXI_arsize(sr_dma_ARSIZE),
        .S01_AXI_arvalid(sr_dma_ARVALID),
        .S01_AXI_awaddr(sr_dma_AWADDR),
        .S01_AXI_awburst(sr_dma_AWBURST),
        .S01_AXI_awcache(sr_dma_AWCACHE),
        .S01_AXI_awlen(sr_dma_AWLEN),
        .S01_AXI_awlock(sr_dma_AWLOCK),
        .S01_AXI_awprot(sr_dma_AWPROT),
        .S01_AXI_awqos(sr_dma_AWQOS),
        .S01_AXI_awready(sr_dma_AWREADY),
        .S01_AXI_awsize(sr_dma_AWSIZE),
        .S01_AXI_awvalid(sr_dma_AWVALID),
        .S01_AXI_bready(sr_dma_BREADY),
        .S01_AXI_bresp(sr_dma_BRESP),
        .S01_AXI_bvalid(sr_dma_BVALID),
        .S01_AXI_rdata(sr_dma_RDATA),
        .S01_AXI_rlast(sr_dma_RLAST),
        .S01_AXI_rready(sr_dma_RREADY),
        .S01_AXI_rresp(sr_dma_RRESP),
        .S01_AXI_rvalid(sr_dma_RVALID),
        .S01_AXI_wdata(sr_dma_WDATA),
        .S01_AXI_wlast(sr_dma_WLAST),
        .S01_AXI_wready(sr_dma_WREADY),
        .S01_AXI_wstrb(sr_dma_WSTRB),
        .S01_AXI_wvalid(sr_dma_WVALID),
        .aclk(pl_clk0),
        .aclk1(pl_clk1),
        .aresetn(peripheral_resetn));
  realesrgan_aes_soc_rst_0 rst
       (.aux_reset_in(1'b1),
        .dcm_locked(1'b1),
        .ext_reset_in(pl_resetn0),
        .mb_debug_sys_rst(1'b0),
        .peripheral_aresetn(peripheral_resetn),
        .slowest_sync_clk(pl_clk0));
  realesrgan_aes_soc_rst_200M_0 rst_200M
       (.aux_reset_in(1'b1),
        .dcm_locked(1'b1),
        .ext_reset_in(pl_resetn0),
        .mb_debug_sys_rst(1'b0),
        .peripheral_aresetn(peripheral_resetn_200M),
        .slowest_sync_clk(pl_clk1));
  realesrgan_aes_soc_zynq_ultra_ps_e_0_0 zynq_ultra_ps_e_0
       (.maxigp0_araddr(ps_control_ARADDR),
        .maxigp0_arburst(ps_control_ARBURST),
        .maxigp0_arcache(ps_control_ARCACHE),
        .maxigp0_arid(ps_control_ARID),
        .maxigp0_arlen(ps_control_ARLEN),
        .maxigp0_arlock(ps_control_ARLOCK),
        .maxigp0_arprot(ps_control_ARPROT),
        .maxigp0_arqos(ps_control_ARQOS),
        .maxigp0_arready(ps_control_ARREADY),
        .maxigp0_arsize(ps_control_ARSIZE),
        .maxigp0_aruser(ps_control_ARUSER),
        .maxigp0_arvalid(ps_control_ARVALID),
        .maxigp0_awaddr(ps_control_AWADDR),
        .maxigp0_awburst(ps_control_AWBURST),
        .maxigp0_awcache(ps_control_AWCACHE),
        .maxigp0_awid(ps_control_AWID),
        .maxigp0_awlen(ps_control_AWLEN),
        .maxigp0_awlock(ps_control_AWLOCK),
        .maxigp0_awprot(ps_control_AWPROT),
        .maxigp0_awqos(ps_control_AWQOS),
        .maxigp0_awready(ps_control_AWREADY),
        .maxigp0_awsize(ps_control_AWSIZE),
        .maxigp0_awuser(ps_control_AWUSER),
        .maxigp0_awvalid(ps_control_AWVALID),
        .maxigp0_bid(ps_control_BID),
        .maxigp0_bready(ps_control_BREADY),
        .maxigp0_bresp(ps_control_BRESP),
        .maxigp0_bvalid(ps_control_BVALID),
        .maxigp0_rdata(ps_control_RDATA),
        .maxigp0_rid(ps_control_RID),
        .maxigp0_rlast(ps_control_RLAST),
        .maxigp0_rready(ps_control_RREADY),
        .maxigp0_rresp(ps_control_RRESP),
        .maxigp0_rvalid(ps_control_RVALID),
        .maxigp0_wdata(ps_control_WDATA),
        .maxigp0_wlast(ps_control_WLAST),
        .maxigp0_wready(ps_control_WREADY),
        .maxigp0_wstrb(ps_control_WSTRB),
        .maxigp0_wvalid(ps_control_WVALID),
        .maxihpm0_fpd_aclk(pl_clk0),
        .pl_clk0(pl_clk0),
        .pl_clk1(pl_clk1),
        .pl_ps_irq0(sr_irq),
        .pl_resetn0(pl_resetn0),
        .saxigp0_araddr(ddr_access_ARADDR),
        .saxigp0_arburst(ddr_access_ARBURST),
        .saxigp0_arcache(ddr_access_ARCACHE),
        .saxigp0_arid({1'b0,1'b0,1'b0,1'b0,1'b0,1'b0}),
        .saxigp0_arlen(ddr_access_ARLEN),
        .saxigp0_arlock(ddr_access_ARLOCK),
        .saxigp0_arprot(ddr_access_ARPROT),
        .saxigp0_arqos(ddr_access_ARQOS),
        .saxigp0_arready(ddr_access_ARREADY),
        .saxigp0_arsize(ddr_access_ARSIZE),
        .saxigp0_aruser(ddr_access_ARUSER[0]),
        .saxigp0_arvalid(ddr_access_ARVALID),
        .saxigp0_awaddr(ddr_access_AWADDR),
        .saxigp0_awburst(ddr_access_AWBURST),
        .saxigp0_awcache(ddr_access_AWCACHE),
        .saxigp0_awid({1'b0,1'b0,1'b0,1'b0,1'b0,1'b0}),
        .saxigp0_awlen(ddr_access_AWLEN),
        .saxigp0_awlock(ddr_access_AWLOCK),
        .saxigp0_awprot(ddr_access_AWPROT),
        .saxigp0_awqos(ddr_access_AWQOS),
        .saxigp0_awready(ddr_access_AWREADY),
        .saxigp0_awsize(ddr_access_AWSIZE),
        .saxigp0_awuser(ddr_access_AWUSER[0]),
        .saxigp0_awvalid(ddr_access_AWVALID),
        .saxigp0_bready(ddr_access_BREADY),
        .saxigp0_bresp(ddr_access_BRESP),
        .saxigp0_bvalid(ddr_access_BVALID),
        .saxigp0_rdata(ddr_access_RDATA),
        .saxigp0_rlast(ddr_access_RLAST),
        .saxigp0_rready(ddr_access_RREADY),
        .saxigp0_rresp(ddr_access_RRESP),
        .saxigp0_rvalid(ddr_access_RVALID),
        .saxigp0_wdata(ddr_access_WDATA),
        .saxigp0_wlast(ddr_access_WLAST),
        .saxigp0_wready(ddr_access_WREADY),
        .saxigp0_wstrb(ddr_access_WSTRB),
        .saxigp0_wvalid(ddr_access_WVALID),
        .saxihpc0_fpd_aclk(pl_clk1));
endmodule
